import importlib.util
from pathlib import Path
import json, tempfile, unittest, tomllib
from unittest.mock import patch,Mock

APP=Path(__file__).resolve().parents[1]/'app'
spec=importlib.util.spec_from_file_location('modes',APP/'modes.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class Tests(unittest.TestCase):
    def setUp(self):
        self.scan=m.inventory
        td=tempfile.TemporaryDirectory();self.addCleanup(td.cleanup)
        h=Path(td.name).resolve(strict=True);off=h/'.codex';relay=h/'.codex-relay';cc=h/'.cc-switch';cp=h/'cockpit'
        for p in (off,cc,cp):p.mkdir()
        ctx=patch.multiple(m,HOME=h,RELAY=relay,OFF=off,UI=relay/'desktop-data',STATE=h/'state',SYNC_DIR=h/'state/HistorySync',CC=cc,CP=cp,
             OC=off/'config.toml',RC=relay/'config.toml',CSET=cc/'settings.json',PSET=cp/'config.json',inventory=lambda:{},db_matches=lambda d:True)
        ctx.start();self.addCleanup(ctx.stop)
        self.orig={'model_provider':'custom','model':'gpt-test','openai_base_url':'https://old.example',
          'model_catalog_json':str(off/m.CAT),'windows':{'sandbox':'elevated'},'mcp_servers':{'test':{'command':'private'}},
          'model_providers':{'custom':{'name':'custom','base_url':'https://relay.example','experimental_bearer_token':'test-only','wire_api':'responses','requires_openai_auth':True}}}
        m.OC.write_text(m.tomlkit.dumps(self.orig),encoding='utf8');(off/m.CAT).write_text('{}');(off/'auth.json').write_text('untouched')
        m.CSET.write_bytes(m.encodej({'currentProviderCodex':'example','preserveCodexOfficialAuthOnSwitch':True,'unifyCodexSessionHistory':True}))
        m.PSET.write_bytes(m.encodej({'codex_auto_switch_enabled':False,'codex_auto_restore_takeover_on_launch':True,'other':4}))
        (cp/'codex_accounts.json').write_bytes(m.encodej({'current_account_id':'old','accounts':[{'id':'old','plan_type':'plus'}]}))
        with m.closing(m.sqlite3.connect(cp/'codex_accounts.sqlite')) as conn:
            conn.executescript("""create table summaries (source integer,account_id text,plan_type text);
                insert into summaries values (0,'1','Plus'),(0,'2','team'),(1,'backup','pro'),(0,'other','api');""")
    def test_pause_resume_without_extra_files(self):
        m.prepare();m.first_run(False)
        h=m.history_module()
        for home in (m.OFF,m.RELAY):
            (home/h.DESKTOP).touch()
            for name,version in ((h.STATE,64),(h.HISTORY,11)):
                with m.closing(m.sqlite3.connect(home/name)) as db:
                    db.executescript(f'create table _sqlx_migrations(version integer);insert into _sqlx_migrations values({version});')
        with patch.object(m.sys,'argv',['modes.py','panel-sync-on']), patch.object(m,'box',return_value=7), patch('builtins.print'):
            m.main()
        self.assertEqual(m.panel_snapshot()['sync'],'off')
        for _ in range(2):
            self.assertTrue(m.set_history(True,lambda _:True))
            self.assertEqual(m.panel_snapshot()['sync'],'on')
            self.assertFalse(m.set_history(False,lambda _:False))
            self.assertTrue(m.set_history(False,lambda _:True))
            self.assertEqual(m.panel_snapshot()['sync'],'off')
        self.assertEqual([x.name for x in m.SYNC_DIR.iterdir()],['paused'])

    def test_sync_change_rechecks_running_after_prompt(self):
        m.prepare();m.first_run(False)
        flag=m.SYNC_DIR/'enabled';m.put(flag,b'1',None)
        with patch.object(m,'running',side_effect=[set(),{'CC Switch'}]):
            self.assertRaises(m.Stop,m.set_history,False,lambda _:True)
        self.assertTrue(flag.is_file())
        with patch.object(m,'inventory',return_value={1:'cockpit-tools.exe'}):
            self.assertTrue(m.panel_snapshot()['busy'])
            self.assertRaises(m.Stop,m.set_history,False,lambda _:self.fail())

    def test_pending_blocks_even_when_disabled(self):
        m.prepare();m.first_run(False)
        m.put(m.SYNC_DIR/'sync-pending.json',b'{}',None)
        self.assertEqual(m.panel_snapshot()['sync'],'blocked')
        self.assertRaises(m.Stop,m.set_history,True,lambda _:self.fail())
        self.assertRaises(m.Stop,m.launch,'relay',lambda _:None)

    def test_stale_scope(self):
        m.prepare();m.first_run(True)
        self.assertIn('匹配 2 个',m.switch_status())
        with m.closing(m.sqlite3.connect(m.CP/'codex_accounts.sqlite')) as conn:
            conn.executescript("delete from summaries; insert into summaries values (0,'new','team');")
        self.assertIn('匹配 0 个',m.switch_status())
        self.assertIn('无法自动切号',m.switch_status())
    def test_no_legacy_fallback(self):
        (m.CP/'codex_accounts.sqlite').unlink()
        self.assertRaises(m.Stop,m.available_accounts)
    def test_cockpit_overlap(self):
        for path in (m.OFF, m.RELAY/'nested', m.CC, m.HOME, m.STATE):
            with self.subTest(path=path), patch.object(m,'CP',path):
                self.assertRaises(m.Stop,m.guard)
    def test_relay_auth_required(self):
        m.prepare()
        self.assertFalse(m.readt(m.RC)['model_providers']['custom']['requires_openai_auth'])
        m.RC.write_text(m.RC.read_text().replace('requires_openai_auth = false','requires_openai_auth = true'))
        self.assertRaises(m.Stop,m.validate_relay)
    def clients(self,processes,handles):
        # Mutable fixtures allow a PID or a window to disappear between scans.
        items={}
        for pid,(mode,role) in processes.items():
            desktop=role in ('desktop','helper')
            name='chatgpt.exe' if desktop else 'codex.exe'
            app=Path(m.os.environ['ProgramFiles'])/'WindowsApps/OpenAI.Codex_test__2p2nqsd0c76g0/app'
            exe=app/name if desktop else app/'resources'/name
            proc=Mock();proc.pid=pid;proc.exe.return_value=str(exe);proc.create_time.return_value=1234
            proc.environ.return_value=m.child_env(mode)
            flags={'server':['app-server'],'helper':['--type=renderer'],'aux':['--remote'],
                   'desktop':['--user-data-dir='+str(m.UI)] if mode=='relay' else []}
            proc.cmdline.return_value=[name,*flags[role]]
            items[pid]=proc
        def names():return {pid:Path(proc.exe.return_value).name for pid,proc in items.items()}
        for ctx in [patch.object(m,'inventory',side_effect=names),patch.object(m,'main_windows',return_value=handles),
                    patch.object(m.psutil,'Process',side_effect=items.__getitem__),
                    patch.object(m.win32ts,'ProcessIdToSessionId',return_value=1)]:
            ctx.start();self.addCleanup(ctx.stop)
        return items

    def test_background_profile_conflict(self):
        items=self.clients({1:('official','desktop'),2:('official','server'),3:('relay','desktop'),
                            4:('relay','server'),5:('official','aux')},{3:333})
        snap=m.panel_snapshot()
        self.assertEqual(snap['current'],'mixed');self.assertFalse(snap['complete'])
        self.assertEqual(snap['windows'],{'relay':{'pid':3,'hwnd':333,'born':1234000}})
        self.assertIn('官方订阅仅后台',snap['activity']);self.assertIn('PID 5',snap['processes'])
        for key in m.TITLES:
            self.assertEqual(snap[key],'Codex');self.assertEqual(m.verify(key),'mismatch')
        del items[1],items[2]
        self.assertEqual(m.panel_snapshot()['current'],'mixed')
        del items[5]
        self.assertEqual(m.verify('relay'),'ok')

    def test_verify_window_server_pair(self):
        items=self.clients({1:('relay','desktop'),2:('relay','server')},{1:111})
        self.assertEqual(m.verify('relay'),'ok');self.assertEqual(m.verify('official'),'mismatch')
        items[2].environ.return_value={};self.assertEqual(m.verify('relay'),'mismatch')
        items[2].environ.return_value=m.child_env('relay')
        items[1].cmdline.return_value=['ChatGPT.exe','--user-data-dir='+str(m.OFF)]
        self.assertEqual(m.verify('relay'),'mismatch');self.assertFalse(m.panel_snapshot()['windows'])

    def test_background_only_never_verifies(self):
        items=self.clients({1:('official','desktop'),2:('official','server')},{})
        self.assertEqual(m.verify('official'),'waiting');del items[1]
        snap=m.panel_snapshot();self.assertTrue(snap['busy']);self.assertFalse(snap['windows'])
        self.assertIn('后端服务',snap['processes']);self.assertEqual(m.verify('official'),'waiting')

    def test_unreadable_or_disappearing_process(self):
        items=self.clients({1:('official','desktop'),2:('official','server')},{1:111})
        for exc in (m.psutil.AccessDenied(1),m.psutil.NoSuchProcess(1)):
            items[1].environ.side_effect=exc
            snap=m.panel_snapshot();self.assertFalse(snap['windows']);self.assertEqual(snap['current'],'unknown')
            self.assertTrue(snap['busy']);self.assertIn('Codex',snap['relay'])
            self.assertEqual(m.verify('official'),'waiting')

    def test_window_selection_keeps_minimized_and_skips_owned_or_hidden(self):
        def enum(visit,context):
            for hwnd in (1,2,3,4,5):visit(hwnd,context)
        with (patch.object(m.win32gui,'EnumWindows',side_effect=enum),
              patch.object(m.win32process,'GetWindowThreadProcessId',return_value=(0,77)),
              patch.object(m.win32gui,'IsWindowVisible',side_effect=lambda h:h!=1),
              patch.object(m.win32gui,'GetWindow',side_effect=lambda h,k:100 if h==2 else 0),
              patch.object(m.win32gui,'GetWindowLong',side_effect=lambda h,k:128 if h==3 else 0)):
            self.assertEqual(m.main_windows({77}),{77:4})

    def test_taskbar_window_with_owner(self):
        with (patch.object(m.win32gui,'EnumWindows',side_effect=lambda visit,ctx:visit(22,ctx)),
              patch.object(m.win32process,'GetWindowThreadProcessId',return_value=(0,77)),
              patch.object(m.win32gui,'IsWindowVisible',return_value=True),
              patch.object(m.win32gui,'GetWindow',return_value=21),
              patch.object(m.win32gui,'GetWindowLong',return_value=0x40000)):
            self.assertEqual(m.main_windows({77}),{77:22})

    def test_different_session_has_no_target(self):
        self.clients({1:('official','desktop'),2:('official','server')},{1:111})
        with patch.object(m.win32ts,'ProcessIdToSessionId',side_effect=lambda pid:2 if pid==1 else 1):
            snap=m.panel_snapshot();self.assertFalse(snap['windows']);self.assertFalse(snap['complete'])

    def test_window_per_environment(self):
        self.clients({1:('official','desktop'),2:('relay','desktop')},{1:111,2:222})
        snap=m.panel_snapshot();self.assertEqual(snap['windows']['official']['hwnd'],111)
        self.assertEqual(snap['windows']['relay']['hwnd'],222);self.assertFalse(snap['complete'])

    def test_cli_and_orphan_helper_are_busy(self):
        items=self.clients({1:('official','helper'),2:('official','aux')},{1:111})
        items[2].exe.return_value=str(m.HOME/'codex.exe')
        items[2].cmdline.return_value=['codex.exe','--private=test-only']
        snap=m.panel_snapshot();self.assertEqual(snap['current'],'unknown');self.assertIn('CLI',snap['processes'])
        self.assertNotIn('test-only',str(snap));self.assertFalse(snap['windows'])
        del items[2];snap=m.panel_snapshot();self.assertTrue(snap['busy']);self.assertEqual(snap['current'],'unknown')

    def test_two_process_sources_and_failed_scan(self):
        with (patch.object(m.win32ts,'WTSEnumerateProcesses',return_value=[(1,1,'ChatGPT.exe',None)]),
              patch.object(m,'process_names',return_value={2:'codex.exe'}) as native):
            self.assertEqual(self.scan(),{1:'chatgpt.exe',2:'codex.exe'})
            native.side_effect=OSError();self.assertRaises(m.Stop,self.scan)

    def test_new_client_before_or_after_sync(self):
        m.prepare();m.first_run(False);m.SYNC_DIR.mkdir();(m.SYNC_DIR/'enabled').touch()
        for scans in ([set(),{m.CLIENT}],[set(),set(),{m.CLIENT}]):
            with (patch.object(m,'running',side_effect=scans),patch.object(m.time,'sleep'),
                  patch.object(m,'MANAGERS',{'relay':m.RC}),patch.object(m,'sync_chats') as sync,
                  patch.object(m.subprocess,'Popen') as manager,patch.object(m,'package') as start):
                self.assertRaises(m.Stop,m.launch,'relay',lambda text:None)
                self.assertEqual(sync.call_count,len(scans)-2);manager.assert_not_called();start.assert_not_called()

    def test_slow_start_and_wrong_login(self):
        m.prepare()
        with patch.object(m.time,'sleep'),patch.object(m,'verify',side_effect=['waiting']*60+['ok','ok']),patch.object(m,'login_state',return_value='ChatGPT'),patch.object(m,'box') as box:
            self.assertRaises(m.Stop,m.confirm_launch,'relay')
            box.assert_not_called()
    def test_login_notice(self):
        m.prepare();m.first_run(False)
        with patch.object(m.time,'sleep'),patch.object(m,'verify',return_value='ok'),patch.object(m,'login_state',return_value='无'),patch.object(m,'box') as box:
            m.confirm_launch('official')
            self.assertIn('重新授权',box.call_args.args[0])
            m.confirm_launch('relay')
            self.assertIn('蓝色',box.call_args.args[0])
    def test_cc_inherits_relay(self):
        m.prepare();m.first_run(False)
        with patch.object(m,'running',side_effect=[set()]*3+[{'CC Switch'}]*5),patch.object(m,'MANAGERS',{'relay':m.RC}),patch.object(m.time,'sleep'),patch.object(m.subprocess,'Popen') as popen,patch.object(m,'package'),patch.object(m,'confirm_launch'):
            m.launch('relay')
            self.assertEqual(popen.call_args.kwargs['env']['CODEX_HOME'],str(m.RELAY))
            self.assertTrue(m.readt(m.RC)['features']['prefer_mxc'])
    def test_relay_mxc_preserves_card(self):
        m.prepare(); before=m.readt(m.RC);official=m.OC.read_bytes()
        m.prefer_relay_mxc(); m.validate_relay()
        before['features']={'prefer_mxc':True}
        self.assertEqual(m.readt(m.RC),before)
        with patch.object(m,'put') as put:
            m.prefer_relay_mxc()
            put.assert_not_called()
        self.assertEqual(m.OC.read_bytes(),official)
    def test_relay_mxc_respects_opt_out(self):
        m.prepare()
        for cfg in ({'features':{'prefer_mxc':False}}, {'windows':{'allow_mxc':False}}, {'windows':{'sandbox':'unelevated'}}):
            m.RC.write_text(m.tomlkit.dumps(cfg),encoding='utf8')
            m.prefer_relay_mxc()
            self.assertEqual(m.readt(m.RC),cfg)
    def test_relay_mxc_in_use(self):
        m.prepare();before=m.RC.read_bytes()
        with patch.object(m,'running',return_value={'Cockpit Tools'}):
            self.assertRaises(m.Stop,m.prefer_relay_mxc)
        self.assertEqual(before,m.RC.read_bytes())
    def test_isolation(self):
        m.prepare();m.prepare();self.assertEqual(m.readt(m.OC),self.orig)
        r=m.readt(m.RC);self.assertNotIn('mcp_servers',r);self.assertNotIn('openai_base_url',r)
        self.assertFalse((m.RELAY/'auth.json').exists());self.assertEqual(Path(r['model_catalog_json']).parent,m.RELAY)
        self.assertNotIn(b'test-only',m.statefile('cc').read_bytes())
        m.first_run(True);m.validate_off(m.readt(m.OC));m.validate_relay()
        self.assertFalse('custom' in m.readt(m.OC).get('model_providers',{}));self.assertEqual(m.readt(m.OC)['mcp_servers'],self.orig['mcp_servers'])
        self.assertEqual((m.OFF/'auth.json').read_text(),'untouched');self.assertEqual(m.readj(m.PSET)['codex_auto_switch_primary_threshold'],0)
        self.assertEqual(m.readj(m.PSET)['codex_auto_switch_selected_account_ids'],['1','2'])
        self.assertTrue(m.readj(m.PSET)['codex_auto_switch_while_running'])
    def test_restore(self):
        cc=m.readj(m.CSET);cp=m.readj(m.PSET);m.prepare();m.first_run(True);m.restore()
        self.assertEqual(m.readj(m.CSET),cc);self.assertEqual(m.readj(m.PSET),cp);self.assertEqual(m.readt(m.OC),self.orig);self.assertTrue(m.RC.exists())
    def test_skip_auto(self):
        m.prepare();m.first_run(False);self.assertFalse(m.readj(m.PSET)['codex_auto_switch_enabled'])
    def test_restore_early(self):
        m.prepare();m.restore();self.assertEqual(m.readt(m.OC),self.orig);self.assertNotIn('codexConfigDir',m.readj(m.CSET))
    def test_refuse_if_running(self):
        with patch.object(m,'running',return_value={'CC Switch'}):self.assertRaises(m.Stop,m.prepare)
        m.prepare()
        with patch.object(m,'running',return_value={'Codex / ChatGPT（含 CLI）'}):self.assertRaises(m.Stop,m.first_run,True)
        self.assertEqual(m.readt(m.OC),self.orig)
    def test_reject_changed_config(self):
        m.prepare();m.OC.write_text('model_provider="other"');self.assertRaises(m.Stop,m.first_run,True)
    def test_reject_wrong_cc_dir(self):
        m.prepare();m.patch(m.CSET,{'codexConfigDir':str(m.OFF)});self.assertRaises(m.Stop,m.validate_relay)
    def test_reject_auth(self):
        m.prepare();(m.RELAY/'auth.json').write_text('not read');self.assertRaises(m.Stop,m.validate_relay)
    def test_card_mismatch(self):
        m.prepare()
        with patch.object(m,'db_matches',return_value=False):self.assertRaises(m.Stop,m.validate_relay)
    def test_conflicts(self):
        for wrong in ('Codex / ChatGPT（含 CLI）','Cockpit Tools'):
            self.assertTrue(m.blockers('relay',{wrong}))
        self.assertTrue(m.blockers('official',{'CC Switch'}));self.assertFalse(m.blockers('official',{'Cockpit Tools'}))
    def test_clean_env(self):
        with patch.dict(m.os.environ,{'OPENAI_API_KEY':'test','CODEX_HOME':'bad','CODEX_SQLITE_HOME':'bad'}):
            self.assertNotIn('OPENAI_API_KEY',m.child_env('relay'));self.assertNotIn('CODEX_SQLITE_HOME',m.child_env('relay'))
            self.assertNotIn('CODEX_HOME',m.child_env('official'));self.assertEqual(m.child_env('relay')['CODEX_HOME'],str(m.RELAY))
    def test_no_stale_write(self):
        self.assertRaises(m.Stop,m.put,m.OC,b'x',b'bad');self.assertEqual(m.readt(m.OC),self.orig)
    def test_migration_retry(self):
        m.prepare()
        with patch.object(m,'patch',side_effect=OSError): self.assertRaises(OSError,m.first_run,True)
        m.first_run(True);self.assertTrue((m.STATE/'ready').exists());self.assertTrue(m.readj(m.PSET)['codex_auto_switch_enabled'])


    def test_panel_snapshot(self):
        m.prepare();m.first_run(False)
        m.SYNC_DIR.mkdir();(m.SYNC_DIR/'enabled').touch()
        with patch.object(m,'runtime_snapshot',return_value=({m.CLIENT,'CC Switch'},{'current':'relay'})):
            snap=m.panel_snapshot();self.assertEqual(snap['current'],'relay')
            self.assertEqual(snap['official'],'CC Switch、Codex');self.assertEqual(snap['relay'],'Codex')
            self.assertNotIn('test-only',json.dumps(snap));self.assertEqual(snap['sync'],'on')
            (m.SYNC_DIR/'sync-pending.json').touch();self.assertEqual(m.panel_snapshot()['sync'],'blocked')
    def test_panel_no_duplicate(self):
        m.prepare();m.first_run(False)
        with patch.object(m,'running',return_value={'CC Switch','Codex / ChatGPT（含 CLI）'}),patch.object(m,'package') as start,patch.object(m,'box') as msg:
            self.assertRaises(m.Stop,m.launch,'relay',lambda msg:None)
            start.assert_not_called();msg.assert_not_called()
    def test_panel_both_modes(self):
        m.prepare();m.first_run(False);m.SYNC_DIR.mkdir();(m.SYNC_DIR/'enabled').touch()
        for key,manager in [('official','Cockpit Tools'),('relay','CC Switch')]:
            events=[]
            with patch.object(m,'running',return_value={manager}),patch.object(m,'MANAGERS',{key:m.RC}),patch.object(m,'sync_chats',side_effect=lambda mode:events.append('sync '+mode)),patch.object(m,'package',side_effect=lambda mode:events.append('open '+mode)),patch.object(m,'verify',return_value='ok'),patch.object(m,'login_state',return_value='ChatGPT' if key=='official' else '无'),patch.object(m.time,'sleep'),patch.object(m,'box') as msg:
                m.launch(key,events.append);msg.assert_not_called()
                self.assertLess(events.index('sync '+key),events.index('open '+key))
                self.assertIn('核对',events[-1]);self.assertEqual(events.count('open '+key),1)
    def test_panel_sync_failure(self):
        m.prepare();m.first_run(False);m.SYNC_DIR.mkdir();(m.SYNC_DIR/'enabled').touch()
        with patch.object(m,'MANAGERS',{'official':m.OC}),patch.object(m,'sync_chats',side_effect=m.Stop('conflict')),patch.object(m,'package') as start,patch.object(m.subprocess,'Popen') as manager:
            self.assertRaises(m.Stop,m.launch,'official',lambda msg:None)
            start.assert_not_called();manager.assert_not_called()


    def test_insecure_source_no_writes(self):
        self.orig['model_providers']['custom']['base_url']='http://relay.example'
        m.OC.write_text(m.tomlkit.dumps(self.orig),encoding='utf8')
        self.assertRaises(m.Stop,m.prepare)
        self.assertFalse(m.RELAY.exists()); self.assertFalse(m.STATE.exists())

    def test_configured_manager_paths(self):
        m.STATE.mkdir(); paths={}
        for mode,exe in m.MANAGERS.items():
            item=m.STATE/exe.name; item.touch(); paths[mode]=str(item)
        path=m.STATE/'managers.json';path.write_bytes(m.encodej(paths))
        self.assertEqual(m.manager_paths(),{k:Path(v) for k,v in paths.items()})
        paths['official']=paths['relay'];path.write_bytes(m.encodej(paths))
        self.assertRaises(m.Stop,m.manager_paths)

    def test_unready_panel(self):
        self.assertFalse(m.panel_snapshot()['ready'])
        m.prepare();self.assertRaises(m.Stop,m.launch,'relay',lambda _:None)
        m.first_run(False);self.assertTrue(m.panel_snapshot()['ready'])
        self.assertEqual(m.panel_snapshot()['sync'],'off')

    def configuration(self):
        spec=importlib.util.spec_from_file_location('configure',APP/'configure.py')
        cfg=importlib.util.module_from_spec(spec);spec.loader.exec_module(cfg)
        cfg.m=m
        return cfg

    def manager_data(self):
        (m.CC/'cc-switch.db').touch()
        data={'ready':False}
        for key,exe in m.MANAGERS.items():
            item=m.HOME/'自定义 目录'/exe.name;item.parent.mkdir(exist_ok=True)
            item.touch();data[key]=str(item)
        return data

    def test_ui_preflight_migrate_edit_restore(self):
        cfg=self.configuration()
        data=self.manager_data()
        with patch.object(m,'powershell'):
            self.assertTrue(cfg.handle('check',data)['checked'])
            self.assertRaises(m.Stop,cfg.handle,'apply',data)
            self.assertFalse(m.RELAY.exists());self.assertFalse(m.STATE.exists())
            data['confirm']=True
            self.assertTrue(cfg.handle('apply',data)['done'])
            m.validate_relay();m.validate_off(m.readt(m.OC))
            self.assertEqual(m.manager_paths()['relay'],Path(data['relay']))
            self.assertFalse(m.readj(m.PSET)['codex_auto_switch_enabled'])
            self.assertFalse((m.SYNC_DIR/'enabled').exists())
            self.assertRaises(m.Stop,cfg.handle,'apply',data)  # stale screen
            moved=m.HOME/'cc-switch.exe';moved.touch()
            data.update(ready=True,relay=str(moved))
            with patch.object(m,'prepare') as prepare:
                cfg.handle('apply',data)
                prepare.assert_not_called()
            self.assertEqual(m.manager_paths()['relay'],moved)
            self.assertRaises(m.Stop,cfg.handle,'restore',{})
            cfg.handle('restore',{'confirm':True})
            self.assertEqual(m.readt(m.OC),self.orig)

    def test_discover_custom_locations_and_saved_priority(self):
        cfg=self.configuration()
        data=self.manager_data()
        saved=m.HOME/'cc-switch.exe';saved.touch()
        fake=Mock();fake.info={'name':'Cockpit-Tools.EXE'};fake.exe.return_value=data['official']
        m.put(m.STATE/'managers.json',m.encodej({'official':'missing','relay':str(saved)}),None)
        with (patch.object(m.psutil,'process_iter',return_value=[fake]),
              patch.object(m,'LOCAL',m.HOME),
              patch.object(cfg,'registered',return_value=[('relay',Path(data['relay'])),('relay',saved)]),
              patch.object(cfg,'shortcuts',return_value=[('official',Path(data['official']))]),
              patch.object(m.subprocess,'Popen') as start):
            result=cfg.discover()
            self.assertEqual(result['official'][0]['origin'],'运行中的程序')
            self.assertEqual(result['relay'][0]['path'],str(saved))
            self.assertEqual(result['relay'][1]['path'],data['relay'])
            self.assertEqual(sum(v['path']==str(saved) for v in result['relay']),1)
            start.assert_not_called()

    def test_portable_manager_folder(self):
        cfg=self.configuration()
        root=m.HOME/'Apps'
        folder=root/'CCSwitch'
        folder.mkdir(parents=True)
        portable=folder/'cc-switch.exe';portable.touch()
        with (patch.object(m.psutil,'process_iter',return_value=[]),
              patch.object(m,'LOCAL',m.HOME),
              patch.object(cfg,'registered',return_value=[]),
              patch.object(cfg,'shortcuts',return_value=[]),
              patch.object(cfg,'fixed_roots',return_value=[root])):
            result=cfg.discover()['relay']
            self.assertIn({'origin':'本地磁盘','path':str(portable)},result)

    def test_server_in_another_session(self):
        self.clients({1:('official','desktop'),2:('official','server')},{1:111})
        with patch.object(m.win32ts,'ProcessIdToSessionId',side_effect=lambda pid:2 if pid==2 else 1):
            snap=m.panel_snapshot()
            self.assertFalse(snap['complete']);self.assertFalse(snap['verified'])
            self.assertIn('其他 Windows 会话',snap['processes'])

    def test_setup_rejects_wrong_exe_or_busy(self):
        cfg=self.configuration();data=self.manager_data()
        for bad in ('cc-switch.exe',data['official'],r'\\remote\share\cc-switch.exe',''):
            self.assertRaises(m.Stop,cfg.validate_paths,dict(data,relay=bad))
        with patch.object(m,'powershell'):
            cfg.handle('check',data)
            with patch.object(m,'running',return_value={m.CLIENT}):
                self.assertRaises(m.Stop,cfg.handle,'apply',dict(data,confirm=True))
        self.assertFalse(m.RELAY.exists());self.assertFalse(m.STATE.exists())

    def test_codex_desktop_name_alternate_volume(self):
        items=self.clients({1:('relay','desktop'),2:('relay','server')},{1:111})
        for pid,proc in items.items():
            exe=Path(proc.exe.return_value)
            proc.exe.return_value=str(Path('Z:/WindowsApps')/exe.relative_to(Path(m.os.environ['ProgramFiles'])/'WindowsApps').with_name('codex.exe'))
        with patch.object(m,'registered_process',return_value=True):
            self.assertEqual(m.verify('relay'),'ok')
            self.assertEqual(m.server_exe(),Path(items[2].exe.return_value))
        with patch.object(m,'registered_process',return_value=False):
            self.assertFalse(m.panel_snapshot()['windows']);self.assertIsNone(m.server_exe())

    def test_relay_separate_flags_and_case(self):
        items=self.clients({1:('relay','desktop'),2:('relay','server')},{1:111})
        items[1].cmdline.return_value=['chatgpt.exe','--user-data-dir',str(m.UI)]
        items[1].environ.return_value={'Codex_Home':'\\\\?\\'+str(m.RELAY),'codex_electron_user_data_path':str(m.UI)}
        self.assertEqual(m.verify('relay'),'ok')
        items[1].cmdline.return_value.append('--user-data-dir='+str(m.OFF))
        self.assertFalse(m.panel_snapshot()['windows'])
        self.assertTrue(m.panel_snapshot()['visible'])

    def test_visible_pair_and_unrelated_process(self):
        items=self.clients({1:('official','desktop'),2:('official','server'),3:('official','aux')},{1:111})
        items[1].cmdline.return_value=['chatgpt.exe','--user-data-dir='+str(Path(m.os.environ['APPDATA'])/'Codex')]
        items[3].exe.return_value=str(m.HOME/'codex.exe')
        snap=m.panel_snapshot()
        self.assertTrue(snap['visible']);self.assertEqual(snap['paired'],['official'])
        self.assertEqual(m.verify('official'),'ok')
        items[3].cmdline.return_value=['codex.exe','app-server']
        self.assertNotEqual(m.verify('official'),'ok')
        items[3].cmdline.return_value=['codex.exe']
        self.assertTrue(snap['busy']);self.assertIn('官方订阅运行中',snap['activity'])
        self.assertIn('Codex',snap['relay'])
        del items[2]
        self.assertFalse(m.panel_snapshot()['paired'])

if __name__=='__main__':unittest.main()
