"""Optional end-to-end check with a private Rex server/socket and a disposable Git repo."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
REX = shutil.which('rex')


def eventually(fn, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(.15)
    raise RuntimeError('timed out: ' + fn.__name__)


def main():
    if not REX:
        raise SystemExit('Install Rex to run this optional smoke test')
    with tempfile.TemporaryDirectory(prefix='cs-rex-', dir='/tmp') as t:
        tmp = Path(t); repo = tmp/'orchard test'; repo.mkdir(); home=tmp/'home'; home.mkdir()
        url = (tmp/'server.sock').as_uri().replace('file:', 'unix:', 1)
        env = {k:v for k,v in os.environ.items() if not k.startswith(('REX_', 'GIT_'))}
        env.update(HOME=str(home), XDG_STATE_HOME=str(tmp/'state'), XDG_CONFIG_HOME=str(tmp/'config'),
                   REX_SERVER=url, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        config = tmp/'init.lua'; config.write_text('dofile(' + json.dumps(str(ROOT/'rex/option-s.lua')) + ')\n')
        def cli(*a, check=True):
            return subprocess.run([REX,'--server',url,'--autostart=false',*a],env=env,
                                  capture_output=True,text=True,check=check,timeout=6)
        def git(*a):
            subprocess.run(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=fixture@localhost',*a],check=True,env=env)
        git('init','-q');(repo/'package.json').write_text('{"dependencies":{"sample-dep":"^1"}}\n'); git('add','.');git('commit','-qm','base')
        (repo/'new.js').write_text('one\ntwo\n')
        with (tmp/'server.log').open('w') as log:
            server=subprocess.Popen([REX,'server','run','--listen',url,'--state-dir',str(tmp/'rex-state'),
                                     '--config',str(config),'--tailscale=false','--restore=false'],env=env,stdout=log,stderr=log)
            try:
                eventually(lambda: cli('whoami','--json',check=False).returncode == 0)
                keymap=json.loads(cli('keymap','--json').stdout)
                shortcuts=[b for b in keymap['bindings'] if b.get('keys')==['alt+s'] and not b.get('mode')]
                assert [b['action'] for b in shortcuts]==['codesnap'] and not keymap.get('diagnostics')
                created=json.loads(cli('new','Test','--window','Agent','-c',str(repo),'--shell=none','--json','--','/bin/sleep','120').stdout)
                sid=created['session_id'];wid=created['initial_windows'][0]['window_id']; origin=created['initial_windows'][0]['block_ids'][0]
                cli('window','new','Other','-s',sid,'--focus=false','--shell=none','--','/bin/sleep','120')
                def view():return json.loads(cli('api','call','-s',sid,'session.view').stdout)
                def window():return next(w for w in view()['windows'] if w['window_id']==wid)
                def action(script=False, refresh=None):
                    args=[str(ROOT/'rex/codesnap.lua'),'--action','codesnap','helper='+str(ROOT/'bin/codesnap')] if script else [shortcuts[0]['action'], '--origin', 'key']
                    if refresh is not None: args.append('refresh='+str(refresh))
                    return json.loads(cli('do','-s',sid,'-b',origin,*args,'--json').stdout)
                def capture(): return cli('capture','-s',sid,'-b',bid,'--trim').stdout
                opened=action(refresh=1);bid=opened['block_ids'][0];lid=opened['layer_id']
                def own():return next(l for l in window()['layers'] if l['layer_id']==lid)
                assert window()['focused_block_id']==origin
                assert own()['bounds']==[.625,.73,.36,.25]
                eventually(lambda: '+2 −0' in capture()); assert len(capture().strip().splitlines())==4
                assert action(script=True).get('already_open')  # independent script must not close this layer
                (repo/'new.js').write_text('one\ntwo\nthree\n');eventually(lambda: '+3 −0' in capture())
                cli('send-key','-s',sid,'-b',bid,'enter');eventually(lambda: own()['bounds']==[.235,.16,.75,.82])
                eventually(lambda: 'sample-dep' in capture() and 'sleep' in capture());assert 'Other /' not in capture()
                cli('send','-s',sid,'-b',bid,'s');eventually(lambda: 'Other /' in capture() and 'entire originating session' in capture())
                cli('send-key','-s',sid,'-b',bid,'escape');eventually(lambda: own()['bounds']==[.625,.73,.36,.25]);action()
                eventually(lambda: all(l['layer_id']!=lid for l in window()['layers']))
                opened=action(script=True, refresh=0);bid=opened['block_ids'][0];lid=opened['layer_id']
                eventually(lambda: '+3 −0' in capture())
                (repo/'new.js').write_text('one\ntwo\nthree\nfour\n');cli('send','-s',sid,'-b',bid,'r')
                eventually(lambda: '+4 −0' in capture());cli('send','-s',sid,'-b',bid,'q')
                eventually(lambda: all(l['layer_id']!=lid for l in window()['layers']))
                assert len(view()['windows'])==2 and window()['focused_block_id']==origin
                print('PASS: Option+S keymap, config and one-shot launch, 4 live lines, lower-right bounds, expand/collapse, window/session scope, toggle/q, origin focus.')
            except Exception as e:
                if 'bid' in locals():print('Card screen:',cli('capture','-s',sid,'-b',bid,'--trim',check=False).stdout)
                if isinstance(e,subprocess.CalledProcessError):print('CLI stderr:',e.stderr)
                raise
            finally:
                server.terminate();server.wait(timeout=8)


if __name__=='__main__':main()
