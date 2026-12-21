"""Run with python -I -B test_history.py. Only synthetic content is written."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import history_sync as hs
import json
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from unittest.mock import patch

class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name).resolve(strict=True)
        self.a=root/'official';self.b=root/'relay';self.store=root/'sync'
        for home in (self.a,self.b):
            home.mkdir()
            (home/'auth.json').write_text(home.name)
            (home/'config.toml').write_text(home.name)
            with closing(sqlite3.connect(home/hs.STATE)) as db:
                db.executescript("""
                  create table _sqlx_migrations(version integer);
                  insert into _sqlx_migrations values(64);
                  create table threads(id text primary key,rollout_path text,source text,created_at int,
                    created_at_ms int,updated_at int,updated_at_ms int,recency_at int,recency_at_ms int,
                    model_provider text,model text,creator_account_id text,creator_user_id text,cwd text,
                    title text,name text,preview text,first_user_message text,has_user_event int,
                    archived int,archived_at int,is_pinned int,thread_section_id text,section_position int,
                    section_entered_at_ms int,tokens_used int,history_mode text,cli_version text,
                    thread_source text,originator text,approval_mode text,sandbox_policy text);
                  create table projects(id text,name text,position int,created_at_ms int,updated_at_ms int);
                  create table project_roots(project_id text,position int,path text);
                """)
        with closing(sqlite3.connect(self.a/hs.HISTORY)) as db:
            db.executescript("""
                create table _sqlx_migrations(version,description,installed_on,success,checksum,execution_time);
                insert into _sqlx_migrations values(11,'x',1,1,1,1);
                create table thread_turns(thread_id text,turn_id text);
                create table thread_items(thread_id text,turn_id text);
                create table thread_history_projection_state(thread_id text,next_rollout_byte_offset int);
            """)
        self.tid=str(uuid.uuid4())
        self.file=self.a/'sessions'/'2026'/'12'/'01'/('rollout-2026-12-01T12-12-12-'+self.tid+'.jsonl')
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(json.dumps({'type':'session_meta','payload':{'id':self.tid,
            'creator_user_id':'local','creator_account_id':'local','model_provider':'openai'}}).encode()+b'\nline1\n')
        with closing(hs.dbopen(self.a/hs.STATE,'rw')) as db:
            db.execute("""insert into threads(id,rollout_path,source,thread_source,creator_user_id,
             creator_account_id,model_provider,title,has_user_event,archived,approval_mode,sandbox_policy)
             values(?,?,'vscode','user','local','local','openai','sample',1,0,'never','disabled')""",(self.tid,str(self.file)))
            db.commit()
        with closing(hs.dbopen(self.a/hs.HISTORY,'rw')) as db:
            db.execute('insert into thread_turns values(?,?)',(self.tid,'one'));db.commit()
        self.peer=self.b/self.file.relative_to(self.a)
    def pull(self,blue=True):
        return hs.synchronize(self.a if blue else self.b,self.b if blue else self.a,self.store,
                'relay' if blue else 'official','custom' if blue else 'openai','model',lambda:True)
    def test_roundtrip(self):
        self.assertEqual(self.pull(),1)
        self.assertEqual(self.pull(),0)
        self.assertEqual(self.pull(False),0)
        with closing(hs.dbopen(self.b/hs.STATE)) as db:
            row=db.execute('select * from threads').fetchone()
            self.assertEqual(row['model_provider'],'custom')
            self.assertIsNone(row['creator_user_id'])
            self.assertEqual(row['approval_mode'],'on-request')
        self.assertNotIn(b'creator_user_id',self.peer.read_bytes())
        self.assertEqual(self.peer.stat().st_size,self.file.stat().st_size)
        original=self.file.read_bytes()
        with self.peer.open('ab') as f:f.write(b'next turn\n')
        with closing(hs.dbopen(self.b/hs.HISTORY,'rw')) as db:
            db.execute("insert into thread_turns values(?,'two')",(self.tid,));db.commit()
        self.assertEqual(self.pull(False),1)
        self.assertEqual(self.file.read_bytes(),original+b'next turn\n')
        with closing(hs.dbopen(self.a/hs.HISTORY)) as db:
            self.assertEqual(db.execute('select count(*) from thread_turns').fetchone()[0],2)
        for h in [self.a,self.b]:
            for name in ('auth.json','config.toml'):self.assertEqual((h/name).read_text(),h.name)
    def test_conflict(self):
        self.pull()
        for f in [self.file,self.peer]:
            with f.open('ab') as w:w.write(str(f).encode())
        before=self.file.read_bytes()
        self.assertRaises(hs.HistoryError,self.pull,False)
        self.assertEqual(before,self.file.read_bytes())
    def test_rollback(self):
        self.pull()
        before=self.file.read_bytes()
        with self.peer.open('ab') as w:w.write(b'next turn\n')
        with patch.object(hs,'stamp',wraps=hs.stamp) as spy:
            raw=spy._mock_wraps
            def interrupted(p):
                if p==self.file and p.read_bytes()!=before:raise OSError('simulated')
                return raw(p)
            spy.side_effect=interrupted
            self.assertRaises(OSError,self.pull,False)
        self.assertEqual(before,self.file.read_bytes())
        self.assertEqual(self.pull(False),1)
    def test_archive(self):
        self.pull()
        with closing(hs.dbopen(self.b/hs.STATE,'rw')) as db:
            db.execute('update threads set archived=1');db.commit()
        self.assertEqual(self.pull(False),1)
        self.assertTrue((self.a/'archived_sessions'/self.file.name).exists())
        self.assertEqual(self.pull(),0)
    def test_delete_does_not_propagate(self):
        self.pull()
        with closing(hs.dbopen(self.b/hs.STATE,'rw')) as db:
            db.execute('delete from threads');db.commit()
        self.peer.unlink()
        self.assertEqual(self.pull(),0)
        self.assertEqual(self.pull(False),0)
        self.assertTrue(self.file.exists())
    def test_unknown_schema_before_initial_pull(self):
        with closing(hs.dbopen(self.a/hs.HISTORY,'rw')) as db:
            db.execute('update _sqlx_migrations set version=12');db.commit()
        self.assertRaises(hs.HistoryError,self.pull)
        self.assertFalse((self.b/hs.HISTORY).exists())
        self.assertFalse(self.store.exists())
    def test_unknown_schema_blocks_sidebar_only(self):
        self.prepare_projects()
        with closing(hs.dbopen(self.b/hs.STATE,'rw')) as db:
            db.execute('update _sqlx_migrations set version=65');db.commit()
        self.assertRaises(hs.HistoryError,self.pull)
        self.assertFalse(self.desktop(self.b)[hs.LOCAL])
    def test_no_live_writes(self):
        with self.assertRaises(hs.HistoryError):
            hs.synchronize(self.a,self.b,self.store,'relay','custom','test',lambda:False)
        self.assertFalse(self.peer.exists())
    def test_compressed(self):
        target=Path(str(self.file)+'.zst')
        target.write_bytes(hs.zstd.ZstdCompressor().compress(self.file.read_bytes()))
        self.file.unlink();self.pull()
        with hs.stream(Path(str(self.peer)+'.zst')) as f:
            first,obj=hs.header(f,self.tid)
            self.assertEqual(obj['payload']['model_provider'],'custom')
            self.assertEqual(f.read(),b'line1\n')

    def desktop(self,home,values=None):
        with closing(hs.dbopen(home/hs.DESKTOP,'rwc')) as db:
            db.execute('create table if not exists settings(scope text,key text,value text,primary key(scope,key)) without rowid')
            if values is not None:
                db.executemany("insert or replace into settings values('global',?,?)",[(k,json.dumps(v)) for k,v in values.items()])
                db.execute("insert or replace into settings values('owner','local-projects',?)",(home.name,))
                db.commit()
            return hs.desktop_values(db)

    def prepare_projects(self):
        self.pull()
        p={k:{'id':k,'rootPaths':['D:\\'+k],'name':k,'createdAt':1,'updatedAt':1,'secret':'exclude'} for k in ['A','B']}
        self.desktop(self.a,{hs.LOCAL:p,hs.ORDER:['B','A'],hs.ASSIGN:{self.tid:{'projectKind':'local','projectId':'A'}},
                              hs.HOSTS:{self.tid:'local'},'unrelated':'official'})
        self.desktop(self.b,{hs.LOCAL:{},'unrelated':'relay'})
        with closing(hs.dbopen(self.b/hs.STATE,'rw')) as db:
            db.execute('insert into project_roots values(?,?,?)',('server-A',0,'d:\\a'));db.commit()

    def test_sidebar_backfill_and_isolation(self):
        self.prepare_projects()
        self.assertEqual(self.pull(False),0)
        self.assertEqual(self.pull(),0)
        v=self.desktop(self.b)
        self.assertEqual(v[hs.ORDER],['B','A'])
        self.assertEqual(v[hs.ASSIGN][self.tid]['projectId'],'A')
        self.assertNotIn('secret',v[hs.LOCAL]['A'])
        self.assertEqual(v[hs.BRIDGE],{'local:'+str(self.b):{'A':'server-A'}})
        with closing(hs.dbopen(self.b/hs.DESKTOP)) as db:
            self.assertEqual(db.execute("select value from settings where scope='owner'").fetchone()[0],'relay')
            self.assertEqual(db.execute("select value from settings where key='unrelated'").fetchone()[0],'"relay"')
        self.pull();self.pull(False)
        self.assertEqual(len(list(self.store.glob('sidebar-*.json'))),1)

    def test_sidebar_project_change_without_messages(self):
        self.prepare_projects();self.pull()
        self.desktop(self.b,{hs.ASSIGN:{self.tid:{'projectKind':'local','projectId':'B'}}})
        self.pull();self.pull(False)
        self.assertEqual(self.desktop(self.a)[hs.ASSIGN][self.tid]['projectId'],'B')
        self.desktop(self.a,{hs.ASSIGN:{},hs.LOOSE:[self.tid]});self.pull()
        self.assertEqual(self.desktop(self.b)[hs.LOOSE],[self.tid])
        self.assertNotIn(self.tid,self.desktop(self.b)[hs.ASSIGN])

    def test_sidebar_legacy_and_explicit_projectless(self):
        self.prepare_projects();self.desktop(self.a,{hs.ASSIGN:{},hs.HOSTS:{}})
        for home in (self.a,self.b):
            with closing(hs.dbopen(home/hs.STATE,'rw')) as db:
                db.execute('update threads set cwd=?',(r'\\?\D:\a',));db.commit()
        self.pull();self.assertEqual(self.desktop(self.b)[hs.ASSIGN][self.tid]['projectId'],'A')
        self.pull(False);self.assertNotIn(self.tid,self.desktop(self.a)[hs.ASSIGN])
        self.desktop(self.a,{hs.LOOSE:[self.tid]});self.pull()
        self.assertNotIn(self.tid,self.desktop(self.b)[hs.ASSIGN])

    def test_sidebar_existing_project_and_id_conflict(self):
        self.prepare_projects()
        self.desktop(self.b,{hs.LOCAL:{'own':{'id':'own','name':'mine','rootPaths':['D:\\a']}},hs.ORDER:['own']})
        self.pull();v=self.desktop(self.b)
        self.assertEqual(v[hs.ASSIGN][self.tid]['projectId'],'own')
        self.assertEqual(v[hs.ORDER],['own','B'])
        self.assertEqual(v[hs.LOCAL]['own']['name'],'mine')
        self.pull(False);self.assertEqual(self.desktop(self.a)[hs.ASSIGN][self.tid]['projectId'],'A')

    def test_sidebar_remote_and_rollback(self):
        self.prepare_projects()
        quiet=iter([True,False])
        with self.assertRaises(hs.HistoryError):
            hs.sync_sidebar(self.a,self.b,self.store,'relay',lambda:next(quiet))
        self.assertEqual(self.desktop(self.b)[hs.LOCAL],{})
        self.assertFalse((self.store/'sidebar.json').exists())
        self.desktop(self.a,{hs.HOSTS:{self.tid:'remote'}});self.pull()
        self.assertNotIn(self.tid,self.desktop(self.b)[hs.ASSIGN])

if __name__=='__main__':unittest.main()
