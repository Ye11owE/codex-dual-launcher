"""Offline pull of local Codex conversations and desktop project metadata."""
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
import datetime
import hashlib
import io
import json
import ntpath
import os
import re
import shutil
import sqlite3
import time

import zstandard as zstd

STATE = 'state_5.sqlite'
HISTORY = 'thread_history_1.sqlite'
PAGES = ('thread_turns', 'thread_items', 'thread_history_projection_state')
META = ('title', 'name', 'preview', 'first_user_message', 'has_user_event', 'archived',
        'archived_at', 'is_pinned', 'thread_section_id', 'section_position', 'section_entered_at_ms')
CONTENT = ('tokens_used', 'updated_at', 'updated_at_ms', 'recency_at', 'recency_at_ms', 'history_mode')
ID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
BLOCK = 1024 * 1024

class HistoryError(Exception):
    pass

def require(ok, message):
    if not ok:
        raise HistoryError(message)

def checkpath(path):
    require(path.resolve() == path.absolute() and not path.is_symlink() and not path.is_junction()
            and (not path.is_file() or path.stat().st_nlink == 1), '检测到历史路径重定向，已停止。')
    return path

def uri(file, mode='ro'):
    checkpath(file)
    for suffix in ('-wal', '-shm', '-journal'):
        checkpath(Path(str(file)+suffix))
    return file.as_uri()+'?mode='+mode

def dbopen(file, mode='ro'):
    db=sqlite3.connect(uri(file,mode),uri=True,timeout=6)
    db.row_factory=sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA trusted_schema=OFF')
    return db

def stamp(p):
    s=p.stat()
    return [p.name,s.st_size,s.st_mtime_ns]

@contextmanager
def stream(p):
    with p.open('rb') as f:
        with (io.BufferedReader(zstd.ZstdDecompressor().stream_reader(f))
              if p.suffix=='.zst' else nullcontext(f)) as src:
            yield src

def header(f,tid,allow_legacy=False):
    raw=f.readline(16*BLOCK)
    obj=json.loads(raw)
    require(raw.endswith(b'\n') and obj.get('type')=='session_meta'
            and (obj['payload'].get('id')==tid or allow_legacy),'历史文件与对话 ID 不符，已停止。')
    return raw,obj

def version(p,tid,row,known=None):
    info=stamp(p)
    if known and known['stat']==info:
        result=dict(known)
    else:
        with stream(p) as f:
            raw,obj=header(f,tid,row is None)
            digest=hashlib.sha256()
            length=0
            while data:=f.read(BLOCK):
                digest.update(data)
                length+=len(data)
            result={'stat':info,'sha':digest.hexdigest(),'bytes':length,
                    'base':(obj['payload'].get('history_base') or {}).get('thread_id')}
        require(info==stamp(p),'对话仍在保存，请稍后重试。')
    result['meta']=hashlib.sha256(json.dumps([row[k] for k in META]).encode()).hexdigest() if row else ''
    return result

def prefix(short,long,tid):
    with stream(short) as a,stream(long) as b:
        header(a,tid);header(b,tid)
        while data:=a.read(BLOCK):
            if data!=b.read(len(data)):return False
        return True

def export_file(src,out,tid,provider,existing=None):
    with stream(src) as f:
        raw,obj=header(f,tid,src.name.endswith(('_'+tid+'.jsonl','_'+tid+'.jsonl.zst')))
        if existing:
            with stream(existing) as old:
                first,oldobj=header(old,tid)
            require(oldobj['payload'].get('history_base')==obj['payload'].get('history_base')
                    and len(first)==len(raw),'对话分支或分页位置出现冲突，未覆盖。')
        else:
            # Keep byte offsets for paginated turns and forked threads. A replica
            # gets the local provider, never the other profile's creator identity.
            data=obj['payload']
            if data.get('id')!=tid:
                data['id']=tid
                if 'session_id' in data:data['session_id']=tid
            data.pop('creator_user_id',None)
            data.pop('creator_account_id',None)
            data['model_provider']=provider
            first=json.dumps(obj,ensure_ascii=False,separators=(',',':')).encode()
            require(len(first)<len(raw),'历史文件头格式不兼容，未写入。')
            first=first.ljust(len(raw)-1)+b'\n'
        with out.open('xb') as dest:
            with (zstd.ZstdCompressor(level=2).stream_writer(dest,closefd=False)
                  if out.suffix=='.zst' else nullcontext(dest)) as writer:
                writer.write(first)
                shutil.copyfileobj(f,writer,BLOCK)
            dest.flush()
            os.fsync(dest.fileno())

def rows(db):
    return {r['id']:dict(r) for r in db.execute('SELECT * FROM threads')
            if r['source'] in ('cli','vscode','exec','appServer') and r['thread_source']!='subagent' and
            (r['has_user_event'] or r['first_user_message'] or r['thread_source']=='user')}

def physical(home,row):
    p=Path(row['rollout_path'].removeprefix('\\\\?\\'))
    tid=row['id']
    require(ID.fullmatch(tid) and p.name.startswith('rollout-') and
            re.fullmatch(r'rollout-[0-9T-]+-'+tid+'(?:_'+ID.pattern+r')?\.jsonl(?:\.zst)?',p.name)
            and any(p.is_relative_to(home/k) for k in ('sessions','archived_sessions')),
            '本地对话引用了环境以外的文件，未同步。')
    checkpath(p)
    if not p.is_file() and p.suffix=='.jsonl':p=checkpath(Path(str(p)+'.zst'))
    require(p.is_file(),'索引中的对话文件暂时不可用，未覆盖另一边的历史。')
    return p

def files(home):
    found={}
    for k in ('sessions','archived_sessions'):
        for f in checkpath(home/k).rglob('rollout-*.jsonl*'):
            if not f.name.endswith(('.jsonl','.jsonl.zst')):continue
            match=ID.search(f.name)
            if match:found.setdefault(match[0],[]).append(f)
    return found

def relative(path,home,archived):
    rel=path.relative_to(home)
    if archived:return Path('archived_sessions')/path.name
    if rel.parts[0]=='sessions':return rel
    match=re.match(r'rollout-(\d{4})-(\d\d)-(\d\d)',path.name)
    require(match,'无法确定对话文件日期。')
    return Path('sessions',*match.groups(),path.name)

def newrow(row,provider,model):
    cols=('id','created_at','created_at_ms','source','cwd','cli_version','thread_source','originator')
    d={k:row[k] for k in cols}
    # Use the local model. Do not import source approval, network or filesystem grants.
    d.update(model_provider=provider, model=model, approval_mode='on-request',
             sandbox_policy='{"type":"read-only"}')
    return d

def check_versions(source,dest):
    # A sidebar-only pull can skip the later ATTACH checks entirely.
    for home in (source,dest):
        for name,expected in ((STATE,64),(HISTORY,11)):
            path=home/name
            if path.exists():
                with closing(dbopen(path)) as db:
                    value=db.execute('SELECT max(version) FROM _sqlx_migrations').fetchone()[0]
                    require(value==expected,'Codex 历史数据库版本已变化，已停止同步，请更新工具。')

def page_schema(db):
    for name,v in (('main',64),('src',64),('pages',11),('origin',11)):
        value=db.execute(f'SELECT max(version) FROM {name}._sqlx_migrations').fetchone()[0]
        require(value==v,'Codex 历史数据库版本已变化，已停止同步，请更新工具。')

def empty_pages(source,dest):
    with closing(dbopen(source)) as src,closing(dbopen(dest,'rwc')) as db:
        for obj in src.execute("""SELECT type,tbl_name,sql FROM sqlite_master
                WHERE sql IS NOT NULL AND type IN ('table','index','trigger')
                ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'index' THEN 1 ELSE 2 END"""):
            if obj['tbl_name'] in (*PAGES,'thread_realtime_items','_sqlx_migrations'):
                db.execute(obj['sql'])
        db.executemany('INSERT INTO _sqlx_migrations VALUES(?,?,?,?,?,?)',
                       src.execute('SELECT * FROM _sqlx_migrations'))
        db.commit()

def pages(db,tid):
    for t in PAGES:
        db.execute(f'DELETE FROM pages.{t} WHERE thread_id=?',(tid,))
        db.execute(f'INSERT INTO pages.{t} SELECT * FROM origin.{t} WHERE thread_id=?',(tid,))

def write_row(db,row,old,rel,dest,provider,model,content):
    d={} if old else newrow(row,provider,model)
    d.update({k:row[k] for k in META})
    if content or not old:d.update({k:row[k] for k in CONTENT})
    p=dest/rel
    d['rollout_path']=str(p.with_suffix('') if p.suffix=='.zst' else p)
    if d['thread_section_id']:
        db.execute('INSERT OR IGNORE INTO main.thread_sections SELECT * FROM src.thread_sections WHERE id=?',
                   (d['thread_section_id'],))
    if old:
        db.execute('UPDATE main.threads SET '+','.join(k+'=?' for k in d)+' WHERE id=?',
                   (*d.values(),row['id']))
    else:
        db.execute('INSERT INTO main.threads('+','.join(d)+') VALUES('+','.join('?' for _ in d)+')',
                   tuple(d.values()))
    if content:pages(db,row['id'])

def projects(db):
    for project in db.execute('SELECT id,name,position,created_at_ms,updated_at_ms FROM src.projects'):
        if db.execute('SELECT 1 FROM main.projects WHERE id=?',(project[0],)).fetchone():continue
        roots=db.execute('SELECT * FROM src.project_roots WHERE project_id=?',(project[0],)).fetchall()
        if not roots or any(db.execute('SELECT 1 FROM main.project_roots WHERE path=? COLLATE NOCASE',
                                      (r['path'],)).fetchone() for r in roots):continue
        db.execute('INSERT INTO main.projects(id,name,position,created_at_ms,updated_at_ms) VALUES(?,?,?,?,?)',project)
        db.executemany('INSERT INTO main.project_roots(project_id,position,path) VALUES(?,?,?)',roots)

def canonical(home,records,manifest,side):
    # Resolve the root independently. The original active tip is retained
    # by pull_history and its paging chain is processed by plan_segments.
    multi=[r for r in records.values() if len(ID.findall(Path(r['rollout_path']).name))==2]
    if not multi:return
    catalog=files(home)
    with closing(dbopen(home/HISTORY)) as hh:
        for r in multi:
            tid=r['id']
            roots=[p for p in catalog.get(tid,[]) if len(ID.findall(p.name))==1]
            if not roots:continue
            saved=manifest.get(tid,{}).get(side,{}).get('stat')
            state=hh.execute('SELECT next_rollout_byte_offset FROM thread_history_projection_state WHERE thread_id=?',(tid,)).fetchone()
            verified=[]
            for p in roots:
                checkpath(p)
                if stamp(p)==saved:
                    verified=[p];break
                if not state:continue
                with stream(p) as f:
                    raw,obj=header(f,tid)
                    size=len(raw)+sum(len(chunk) for chunk in iter(lambda:f.read(BLOCK),b''))
                if size==state[0]:verified.append(p)
            if len(verified)>1:
                hashes=set()
                for p in verified:
                    with stream(p) as f:hashes.add(hashlib.file_digest(f,'sha256').digest())
                require(len(hashes)==1,'同一对话有两份不同的主文件，未覆盖。')
            require(verified,'无法确认双编号对话的主文件，请先检查本地历史。')
            r['rollout_path']=str(verified[0])

def resolve_parent(catalog,tid,source):
    # Earlier local migrations put an original ID *after* the new thread ID.
    # Accept that file only when its stored pagination boundary and turn IDs agree.
    choices=[p for paths in catalog.values() for p in paths
             if p.name.endswith(('_'+tid+'.jsonl','_'+tid+'.jsonl.zst'))]
    if not choices:return None
    with closing(dbopen(source/HISTORY)) as db:
        state=db.execute('SELECT next_rollout_byte_offset FROM thread_history_projection_state WHERE thread_id=?',(tid,)).fetchone()
        known={r[0] for r in db.execute('SELECT turn_id FROM thread_turns WHERE thread_id=?',(tid,))}
    if not state or not known:return None
    for choice in choices:
        checkpath(choice)
        observed=set();size=0
        with stream(choice) as f:
            for line in f:
                size+=len(line)
                if b'"turn_id"' in line:
                    value=json.loads(line).get('payload')
                    if isinstance(value,dict) and value.get('turn_id'):observed.add(value['turn_id'])
        if size==state[0] and known.issubset(observed):
            return choice
    return None

def plan(source,dest,src,dst,manifest,fromkey,tokey,omit):
    catalog=files(source);other=files(dest)
    todo=list(src)
    pending=[];seen=set();page_only=set()
    while todo:
        tid=todo.pop()
        if tid in seen or tid in omit:continue
        seen.add(tid)
        require(ID.fullmatch(tid),'无效的本地对话编号。')
        row=src.get(tid);old=dst.get(tid)
        legacy=False
        if row:path=physical(source,row)
        else:
            if tid not in catalog:
                if tid in manifest and fromkey in manifest[tid] and tid in other:
                    continue
                path=resolve_parent(catalog,tid,source)
                if path is None:
                    page_only.add(tid)
                    continue
                legacy=True
            else:
                require(len(catalog.get(tid,[]))==1,'分支的上游历史缺失或不唯一。')
                path=checkpath(catalog[tid][0])
        if old:existing=physical(dest,old)
        else:
            candidates=other.get(tid,[])
            require(len(candidates)<=1,'目标目录有多份未登记的同名历史，未覆盖。')
            existing=checkpath(candidates[0]) if candidates else None
        prior=manifest.get(tid,{})
        a=prior.get(fromkey);b=prior.get(tokey)
        current=version(path,tid,row,a)
        if current['base']:todo.append(current['base'])
        if b and not existing:
            # Local deletion is never propagated, nor silently undone.
            continue
        local=version(existing,tid,old,b) if existing else None
        newcontent=not local or current['sha']!=local['sha']
        if newcontent and local:
            if a and a['sha']==current['sha']:continue
            if not b or b['sha']!=local['sha']:
                if local['bytes']>current['bytes'] and prefix(path,existing,tid):continue
                require(current['bytes']>local['bytes'] and prefix(existing,path,tid),
                        '同一对话两边都续写过，已保留两个版本。请先处理冲突。')
        changed_meta=row and (not old or current['meta']!=local['meta'])
        if not newcontent and old and changed_meta and a and current['meta']==a['meta']:continue
        if not newcontent and not changed_meta:
            manifest[tid]={fromkey:current,tokey:local}
            continue
        if old and changed_meta and a and b and current['meta']!=a['meta'] and local['meta']!=b['meta']:
            # A rename/pin/archive made locally must not be lost to a stale peer.
            for k in ('name','is_pinned','archived','archived_at','thread_section_id'):
                if row[k]!=old[k] and not newcontent:
                    raise HistoryError('同一对话的标题、置顶或归档状态在两边都发生了变化。两边均已保留。')
        if existing:
            rel=relative(existing,dest,row['archived']) if row else existing.relative_to(dest)
        else:
            rel=relative(path,source,row['archived']) if row else path.relative_to(source)
            if legacy:
                rel=Path('archived_sessions')/re.sub(ID.pattern+'_','',path.name,count=1)
        out=checkpath(dest/rel)
        require(out==existing or not out.exists(),'目标已有不同的对话文件，未覆盖。')
        pending.append((tid,path,existing,rel,current,local,newcontent))
    return pending,page_only

def active_chain(home,tid,tip,catalog,root):
    # A retried turn can keep the public thread ID while its physical pages
    # use the second UUID. Only follow the active path, never sibling retries.
    chain={}
    with closing(dbopen(home/HISTORY)) as db:
        while True:
            checkpath(tip)
            ids=ID.findall(tip.name)
            require(len(ids)==2 and ids[0]==tid and ids[1]!=tid and ids[1] not in chain,
                    '续聊分段编号异常，未覆盖。')
            key=ids[1]
            with stream(tip) as f:
                raw,obj=header(f,tid)
            base=obj['payload'].get('history_base')
            if not base and not chain:return {}
            require(base and ID.fullmatch(base['thread_id']) and base['end_byte_offset']>0,
                    '无法确认续聊分段的起点。')
            state=db.execute('SELECT next_rollout_byte_offset,next_rollout_ordinal FROM '
                             'thread_history_projection_state WHERE thread_id=?',(key,)).fetchone()
            require(state and state[0]>=len(raw) and state[1]>base['end_ordinal_exclusive']
                    and (tip.suffix=='.zst' or state[0]==tip.stat().st_size),
                    '续聊分段还未完成保存，请稍后重试。')
            chain[key]=(tip,base,state[0],len(raw))
            parent=base['thread_id']
            if parent==tid:break
            matches=[p for p in catalog if ID.findall(p.name)==[tid,parent]]
            require(len(matches)==1,'找不到唯一的上游续聊分段。')
            tip=matches[0]
    parent=root
    start=0
    for part,base,_,_ in reversed(chain.values()):
        with stream(parent) as f:
            raw,obj=header(f,tid)
            if parent==root:
                start=(obj['payload'].get('history_base') or {}).get('end_ordinal_exclusive',0)
            offset=base['end_byte_offset']
            ordinal=base['end_ordinal_exclusive']
            require(offset>=len(raw) and ordinal>start,'续聊起点无效，未覆盖。')
            # Count complete records up to the precise fork boundary.
            remaining=offset-len(raw)
            lines=1
            while remaining:
                chunk=f.read(min(BLOCK,remaining))
                require(chunk,'续聊分段缺少上游消息，未覆盖。')
                lines+=chunk.count(b'\n')
                remaining-=len(chunk)
                if not remaining:require(chunk.endswith(b'\n'),'续聊起点不在消息边界，未覆盖。')
            require(start+lines==ordinal,'续聊分段与上游消息序号不符，未覆盖。')
            start=ordinal
            parent=part
    return dict(reversed(chain.items()))


def settings_suffix(short,long,tid):
    # Opening an old conversation may append settings without a user turn.
    with stream(short) as a,stream(long) as b:
        header(a,tid);header(b,tid)
        while chunk:=a.read(BLOCK):
            if chunk!=b.read(len(chunk)):return False
        for line in b:
            item=json.loads(line)
            if item.get('type')!='event_msg' or item['payload'].get('type')!='thread_settings_applied':
                return False
    return True


def plan_segments(source,dest,src,dst,tips,manifest,fromkey,tokey,omit,cutoff):
    pending=[];owners={};links={};cache={}
    def catalog(home,tid):
        if home not in cache:cache[home]=files(home)
        return cache[home].get(tid,[])
    for tid in (src.keys() & (tips[0].keys() | tips[1].keys())) - omit:
        row=src[tid];old=dst.get(tid)
        prior=manifest.get(tid,{})
        if not old and tokey in prior:continue
        # Leave dormant, pre-existing migrations alone until used again.
        if old and prior and max(row['updated_at'] or 0,old['updated_at'] or 0)<cutoff:
            if tid in tips[1]:omit.add(tid)
            continue
        chains=[]
        for home,r,paths in ((source,row,tips[0]),(dest,old,tips[1])):
            tip=paths.get(tid)
            if tip and tip!=physical(home,r):
                chains.append(active_chain(home,tid,tip,catalog(home,tid),physical(home,r)))
            else:chains.append({})
        left,right=chains
        if not left and not right:continue
        n=min(len(left),len(right))
        require(list(left)[:n]==list(right)[:n],'同一对话有两条不同的续聊分支，已保留两边。')
        if old:
            a=physical(source,row);b=physical(dest,old)
            va=version(a,tid,row,prior.get(fromkey));vb=version(b,tid,old,prior.get(tokey))
            if va['sha']!=vb['sha']:
                if va['bytes']>vb['bytes']:
                    require((not right and prefix(b,a,tid)) or settings_suffix(b,a,tid),
                            '续聊前的记录有冲突，未覆盖。')
                else:
                    require((not left and prefix(a,b,tid)) or settings_suffix(a,b,tid),
                            '目标环境也有新消息，未覆盖。')
        if len(right)>len(left):
            # A stale parent must never make the newer local branch disappear.
            if left:
                last=next(reversed(left))
                require(settings_suffix(right[last][0],left[last][0],tid) or
                        prefix(left[last][0],right[last][0],tid),'续聊记录已分叉，未覆盖。')
            omit.add(tid)
            continue
        extra=[]
        for key,(p,base,size,head) in left.items():
            require(key not in src and key not in dst and key not in owners and key not in manifest,
                    '续聊分段与独立对话编号冲突，未覆盖。')
            v=version(p,tid,None)
            require(v['bytes']+head==size,'续聊分段与分页进度不符。')
            existing=None;local=None
            if key in right:
                existing,other,_,oldhead=right[key]
                require(base==other and head==oldhead,'续聊起点不一致，未覆盖。')
                local=version(existing,tid,None)
                rel=existing.relative_to(dest)
                if v['sha']==local['sha']:continue
                if local['bytes']>v['bytes'] and prefix(p,existing,tid):
                    if key==next(reversed(left)):omit.add(tid)
                    else:require(settings_suffix(p,existing,tid),'上游分段也有新消息，未覆盖。')
                    continue
                require(v['bytes']>local['bytes'] and prefix(existing,p,tid),
                        '两边的续聊分段都有独立更新，已保留两边。')
            else:
                rel=relative(p,source,row['archived'])
                require(not checkpath(dest/rel).exists() and not any(
                    ID.findall(f.name)==[tid,key] for f in catalog(dest,tid)),
                    '发现未登记的重复续聊分段，请先核对。')
                if (dest/HISTORY).exists():
                    with closing(dbopen(dest/HISTORY)) as db:
                        require(not any(db.execute(f'SELECT 1 FROM {table} WHERE thread_id=? LIMIT 1',
                            (key,)).fetchone() for table in PAGES),'目标已有独立分页记录，未覆盖。')
            with closing(dbopen(source/HISTORY)) as db:
                turns={r[0] for r in db.execute('SELECT turn_id FROM thread_turns WHERE thread_id=?',(key,))}
                end=db.execute('SELECT next_rollout_ordinal FROM thread_history_projection_state '
                               'WHERE thread_id=?',(key,)).fetchone()[0]
            ordinal=base['end_ordinal_exclusive']
            with stream(p) as f:
                for line in f:
                    ordinal+=1
                    if b'"turn_id"' in line:
                        event=json.loads(line).get('payload')
                        if isinstance(event,dict):turns.discard(event.get('turn_id'))
            require(not turns and ordinal==end,'续聊消息与分页索引不匹配，未覆盖。')
            extra.append((key,p,existing,rel,v,local,True))
            owners[key]=tid
        if tid in omit:continue
        pending.extend(extra)
        last=next(reversed(left))
        links[tid]=right[last][0].relative_to(dest) if last in right else extra[-1][3]
    return pending,owners,links


def backup(db,file):
    with closing(sqlite3.connect(file)) as other:
        db.backup(other)

def pull_history(source,dest,store,tokey,provider,model,quiet,omit=()):
    """Pull only into the inactive profile. The caller holds the launcher mutex."""
    require(tokey in ('official','relay') and provider in ('custom','openai'),'未知目标环境或线路。')
    fromkey='official' if tokey=='relay' else 'relay'
    for p in (source,dest,store):checkpath(p)
    require(source!=dest and quiet(),'请先退出 Codex 再同步。')
    check_versions(source,dest)
    store.mkdir(parents=True,exist_ok=True)
    mark=checkpath(store/'history.json')
    guard=checkpath(store/'sync-pending.json')
    require(not guard.exists(),'上次历史同步意外中断，已暂停。请检查恢复记录 sync-pending.json。')
    info=json.loads(mark.read_bytes()) if mark.exists() else {'version':1,'threads':{}}
    require(info['version']==1,'历史同步记录版本不兼容。')
    manifest=info['threads']
    if not (source/STATE).exists():return 0
    with closing(dbopen(source/STATE)) as srcdb:
        src=rows(srcdb)
    if not src:return 0
    require((source/HISTORY).is_file() and (dest/STATE).is_file(),'缺少分页库或目标历史索引。')
    with closing(dbopen(dest/STATE)) as dstdb:
        dst=rows(dstdb)
    # Keep the original active path before canonical resolves its base file.
    tips=[{t:physical(home,r) for t,r in records.items()
           if len(ID.findall(Path(r['rollout_path']).name))==2 and t not in omit}
          for home,records in ((source,src),(dest,dst))]
    canonical(source,src,manifest,fromkey)
    canonical(dest,dst,manifest,tokey)
    omit=set(omit)
    enabled=checkpath(store/'enabled')
    cutoff=int(enabled.stat().st_mtime) if enabled.is_file() else 0
    extra,owners,links=plan_segments(source,dest,src,dst,tips,manifest,fromkey,tokey,omit,cutoff)
    pending,page_only=plan(source,dest,src,dst,manifest,fromkey,tokey,omit)
    pending.extend(extra)
    changed={owners.get(t,t) for t,*_ in pending}
    count=len(changed & src.keys())
    if not pending:return 0
    needed=sum(p.stat().st_size for _,p,_,_,_,_,_ in pending)
    require(shutil.disk_usage(dest).free>needed+(source/HISTORY).stat().st_size+256*BLOCK,
            '磁盘空间不足，未开始同步。')
    batch=store/('sync-'+str(time.time_ns()))
    batch.mkdir()
    saved=batch/'previous';saved.mkdir()
    staged=batch/'new';staged.mkdir()
    moves=[]
    for tid,path,existing,rel,current,local,content in pending:
        if content or dest/rel!=existing:
            out=staged/(tid+rel.suffix)
            identity=owners.get(tid,tid)
            export_file(path,out,identity,provider,existing)
            require(version(out,identity,src.get(tid))['sha']==current['sha'],'历史复制校验失败。')
            moves.append((existing,out,dest/rel))
    require(quiet(),'同步期间客户端已启动，未切换历史。')
    for _,path,existing,_,current,local,_ in pending:
        require(stamp(path)==current['stat'] and (not existing or stamp(existing)==local['stat']),
                '历史记录正在变化，请关闭客户端重试。')
    newdb=not (dest/HISTORY).exists()
    if newdb:
        empty_pages(source/HISTORY,batch/HISTORY)
        (batch/HISTORY).rename(dest/HISTORY)
    applied=[]
    committed=False
    with closing(dbopen(dest/STATE,'rw')) as db:
        db.execute('ATTACH DATABASE ? AS src',(uri(source/STATE),))
        db.execute('ATTACH DATABASE ? AS origin',(uri(source/HISTORY),))
        db.execute('ATTACH DATABASE ? AS pages',(uri(dest/HISTORY,'rw'),))
        page_schema(db)
        backup(db,batch/STATE)
        if mark.exists():shutil.copyfile(mark,batch/'history.json')
        record={'target':tokey,'folder':batch.name,'new_pages':newdb,
                'files':[[str(old.relative_to(dest)) if old else None,tmp.name,str(final.relative_to(dest))]
                         for old,tmp,final in moves]}
        (batch/'recovery.json').write_text(json.dumps(record),encoding='utf8')
        guard.write_text(json.dumps(record),encoding='utf8')
        try:
            db.execute('BEGIN IMMEDIATE')
            projects(db)
            for base in page_only:
                if not db.execute('SELECT 1 FROM pages.thread_turns WHERE thread_id=?',(base,)).fetchone():
                    pages(db,base)
            for tid,path,existing,rel,current,local,content in pending:
                if tid in src:
                    write_row(db,src[tid],dst.get(tid),rel,dest,provider,model,content)
                elif content:pages(db,tid)
            for tid in links.keys() & changed:
                # Attach the active segment to the same sidebar row. Its own
                # projection stays keyed by the second UUID, just as in Codex.
                active=dest/links[tid]
                fields={'rollout_path':str(active.with_suffix('') if active.suffix=='.zst' else active)}
                if tid in owners.values():
                    fields.update({k:src[tid][k] for k in CONTENT})
                db.execute('UPDATE main.threads SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',
                           (*fields.values(),tid))
            require(quiet(),'检测到客户端正在启动，已停止。')
            for old,tmp,final in moves:
                final.parent.mkdir(parents=True,exist_ok=True)
                checkpath(final)
                previous=saved/tmp.name
                if old:old.rename(previous)
                applied.append((old,previous,final,tmp))
                tmp.rename(final)
            for tid,path,existing,rel,current,local,content in pending:
                require(stamp(path)==current['stat'],'源文件发生变化，已停止。')
                if tid in owners:continue
                mirror=dict(current,stat=stamp(dest/rel))
                manifest[tid]={fromkey:current,tokey:mirror}
            info.update(target=tokey,count=count,at=datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            tmpmark=batch/'next.json'
            tmpmark.write_text(json.dumps(info),encoding='utf8')
            db.commit()
            committed=True
            os.replace(tmpmark,mark)
            guard.unlink()
        except BaseException:
            if not committed:
                db.rollback()
                for old,previous,final,tmp in reversed(applied):
                    if not tmp.exists():final.rename(tmp)
                    if old:previous.rename(old)
                guard.unlink()
            raise
    return count

# Desktop project IDs and assignments are distinct from state_5.projects and threads.project_id.
DESKTOP = '.codex-global-state.sqlite'
LOCAL = 'local-projects'
ORDER = 'project-order'
ASSIGN = 'thread-project-assignments'
HOSTS = 'thread-project-membership-host-ids'
LOOSE = 'projectless-thread-ids'
BRIDGE = 'app-server-project-id-by-legacy-project-id-by-host'
SIDEBAR = {LOCAL:dict, ORDER:list, ASSIGN:dict, HOSTS:dict, LOOSE:list, BRIDGE:dict}


def desktop_values(db):
    data={}
    for key,kind in SIDEBAR.items():
        row=db.execute("SELECT value FROM settings WHERE scope='global' AND key=?",(key,)).fetchone()
        value=json.loads(row[0]) if row else kind()
        require(isinstance(value,kind),'桌面项目记录格式变化，未覆盖原分组。')
        data[key]=value
    return data


def root_key(path):
    return ntpath.normcase(ntpath.normpath(path.removeprefix('\\\\?\\')))


def project_roots(project):
    paths=project.get('rootPaths')
    if not isinstance(paths,list) or not all(isinstance(p,str) and ntpath.isabs(p) for p in paths):
        return ()
    return tuple(root_key(p) for p in paths)


def match_projects(src,dst):
    # Never transfer remote connections, access grants, owner preferences or account data.
    translation={}
    for pid in dict.fromkeys([*src[ORDER],*src[LOCAL]]):
        item=src[LOCAL].get(pid)
        if not item or item.get('id')!=pid or not isinstance(item.get('name'),str):continue
        roots=project_roots(item)
        if not roots or item.get('hostId','local')!='local':continue
        if pid in dst[LOCAL]:
            if project_roots(dst[LOCAL][pid])==roots:translation[pid]=pid
            continue
        matches=[k for k,x in dst[LOCAL].items() if x.get('hostId','local')=='local'
                 and project_roots(x)==roots]
        if len(matches)==1:
            translation[pid]=matches[0]
        elif not matches:
            dst[LOCAL][pid]={k:item[k] for k in ('id','name','rootPaths','createdAt','updatedAt') if k in item}
            if pid not in dst[ORDER]:dst[ORDER].append(pid)
            translation[pid]=pid
    return translation


def membership(data,tid,cwd):
    # None means unknown. The empty string is a deliberate 'no project' choice.
    if data[HOSTS].get(tid,'local')!='local':return None
    if tid in data[LOOSE]:return ''
    item=data[ASSIGN].get(tid)
    if item is not None:
        return item.get('projectId') if item.get('projectKind')=='local' else None
    if not cwd or tid in data[HOSTS]:return None
    matches=[pid for pid,p in data[LOCAL].items() if p.get('hostId','local')=='local'
             and root_key(cwd) in project_roots(p)]
    return matches[0] if len(matches)==1 else None


def merge_sidebar(src,dst,threads,baseline,tokey):
    mapping=match_projects(src,dst)
    fromkey='official' if tokey=='relay' else 'relay'
    for tid,(cwd,local_cwd) in threads.items():
        a=membership(src,tid,cwd)
        if a is None or (a and a not in mapping):continue
        if dst[HOSTS].get(tid,'local')!='local':continue
        if tid in dst[ASSIGN] and dst[ASSIGN][tid].get('projectKind')!='local':continue
        b=membership(dst,tid,None)
        wanted=mapping[a] if a else ''
        prior=baseline.get(tid,{})
        # Do not write an inferred legacy association back into the original profile.
        if (b is None and wanted and prior.get(tokey)==wanted and prior.get(fromkey)==a
                and membership(dst,tid,local_cwd)==wanted):continue
        # A fresh/empty profile cannot ungroup an existing project. Also preserve
        # independent changes on the receiving side until the next reverse pull.
        if b is not None and b!=wanted:
            if not prior or prior.get(tokey)!=b or prior.get(fromkey)==a:continue
        if wanted:
            if b!=wanted:dst[ASSIGN][tid]={'projectKind':'local','projectId':wanted}
            if tid in dst[LOOSE]:dst[LOOSE].remove(tid)
        else:
            dst[ASSIGN].pop(tid,None)
            if tid not in dst[LOOSE]:dst[LOOSE].append(tid)
        if tid in src[HOSTS]:dst[HOSTS][tid]='local'
        baseline[tid]={fromkey:a,tokey:wanted}
    return mapping


def link_backend(dest,db,dst,ids):
    # Derive the target host and backend IDs locally. Never copy the other home path as host.
    by_id={}
    for pid,path in db.execute('SELECT project_id,path FROM project_roots ORDER BY position'):
        by_id.setdefault(pid,[]).append(root_key(path))
    for pid in ids:
        roots=project_roots(dst[LOCAL][pid])
        matches=[k for k,paths in by_id.items() if tuple(paths)==roots]
        if len(matches)==1:
            dst[BRIDGE].setdefault('local:'+str(dest),{}).setdefault(pid,matches[0])


def sync_sidebar(source,dest,store,tokey,quiet,omit=()):
    if not all((p/DESKTOP).is_file() and (p/STATE).is_file() for p in (source,dest)):return 0
    require(quiet(),'请先退出 Codex 再同步项目分组。')
    checkpoint=checkpath(store/'sidebar.json')
    previous=json.loads(checkpoint.read_bytes()) if checkpoint.exists() else {}
    baseline=previous.copy()
    with closing(dbopen(source/DESKTOP)) as origin:
        src=desktop_values(origin)
    if not src[LOCAL] and not src[LOOSE]:return 0
    with closing(dbopen(source/STATE)) as origin,closing(dbopen(dest/STATE)) as target:
        source_rows=rows(origin)
        target_rows=rows(target)
        ids=(source_rows.keys() & target_rows.keys()) - set(omit)
        threads={t:(source_rows[t]['cwd'],target_rows[t]['cwd']) for t in sorted(ids)}
        with closing(dbopen(dest/DESKTOP,'rw')) as db:
            db.execute('BEGIN IMMEDIATE')
            before=desktop_values(db)
            dst=desktop_values(db)
            mapping=merge_sidebar(src,dst,threads,baseline,tokey)
            link_backend(dest,target,dst,mapping.values())
            changes=[k for k in SIDEBAR if before[k]!=dst[k]]
            if not changes and previous==baseline:return 0
            if changes:
                # Minimal preimage for recovery, excluding all unrelated desktop settings.
                backup_file=checkpath(store/('sidebar-'+tokey+'-'+str(time.time_ns())+'.json'))
                old={k:None for k in changes}
                for k in changes:
                    row=db.execute("SELECT value FROM settings WHERE scope='global' AND key=?",(k,)).fetchone()
                    if row:old[k]=row[0]
                with backup_file.open('x',encoding='utf8') as f:
                    json.dump({'settings':old,'baseline':previous},f)
                for k in changes:
                    db.execute("""INSERT INTO settings(scope,key,value) VALUES('global',?,?)
                        ON CONFLICT(scope,key) DO UPDATE SET value=excluded.value""",
                        (k,json.dumps(dst[k],ensure_ascii=False,separators=(',',':'))))
            require(quiet(),'检测到客户端已启动，项目分组修改已撤回。')
            db.commit()
    if previous!=baseline:
        tmp=checkpath(store/('sidebar-'+str(time.time_ns())+'.tmp'))
        with tmp.open('x',encoding='utf8') as f:json.dump(baseline,f)
        os.replace(tmp,checkpoint)
    return len(changes)


def synchronize(source,dest,store,tokey,provider,model,quiet,omit=()):
    count=pull_history(source,dest,store,tokey,provider,model,quiet,omit)
    # Project moves and the initial desktop backfill need no new chat turns.
    sync_sidebar(source,dest,store,tokey,quiet,omit)
    return count
