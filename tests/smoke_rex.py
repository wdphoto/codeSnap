"""Optional end-to-end check with a private Rex server/socket and a disposable Git repo."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
REX = shutil.which('rex')


def eventually(fn, seconds=8, description=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = fn()
        if value:
            return value
        time.sleep(.15)
    raise RuntimeError('timed out: ' + (description or fn.__name__))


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
        def cli(*a, check=True, timeout=6):
            return subprocess.run([REX,'--server',url,'--autostart=false',*a],env=env,
                                  capture_output=True,text=True,check=check,timeout=timeout)
        def git(*a):
            subprocess.run(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=fixture@localhost',*a],check=True,env=env)
        git('init','-q'); (repo/'base.py').write_text('a = 1\nb = 2\nc = 3\n')
        (repo/'package.json').write_text('{"dependencies":{"sample-dep":"^1"}}\n'); git('add','.');git('commit','-qm','base')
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
                    block = window()['focused_block_id']  # the context a shortcut gets from Rex
                    return json.loads(cli('do','-s',sid,'-b',block,*args,'--json').stdout)
                def open_card(**args):
                    opened = action(**args)
                    card = opened['block_ids'][0]
                    assert window()['focused_block_id'] == card, 'new card did not take keyboard focus'
                    return card, opened['layer_id']

                def capture(): return cli('capture','-s',sid,'-b',bid,'--trim').stdout
                def own(): return next(l for l in window()['layers'] if l['layer_id']==lid)
                def helper_pid(): return json.loads(cli('block','call','-s',sid,'-b',bid,'process').stdout)['child']['pid']

                def at(bounds):
                    actual = own()['bounds']
                    return len(actual)==len(bounds) and all(math.isclose(a, b, abs_tol=1e-8) for a, b in zip(actual, bounds))

                def wait_screen(*parts):
                    # Check one frame. Two captures can straddle a refresh.
                    def match():
                        frame = capture()
                        return frame if all(part in frame for part in parts) else None
                    return eventually(match, description=f'card containing {parts!r}')

                def press(key, *parts, bounds=None):
                    # Address the session, not the card: a targeted send would mask a focus bug.
                    cli('send-key','-s',sid,key)
                    if bounds is not None:
                        eventually(lambda: at(bounds), description=f'layer bounds {bounds}')
                    if parts:
                        wait_screen(*parts)

                def wait_closed():
                    eventually(lambda: all(l['layer_id'] != lid for l in window()['layers']), description='card layer removed')
                    # A detached block would leave no bottom tab but still be running.
                    blocks = json.loads(cli('api', 'call', '-s', sid, 'session.list_blocks').stdout)['blocks']
                    assert all(b['block_id'] != bid for b in blocks)
                    assert window()['focused_block_id'] == origin

                def shortcut_close():
                    closed = action()
                    assert closed['block_id'] == bid
                    wait_closed()

                def quit_card():
                    assert window()['focused_block_id']==bid
                    cli('send','-s',sid,'q')  # ordinary input to the focused terminal
                    wait_closed()

                bid, lid = open_card(refresh=1)
                full_card = [.32, .375, .36, .25]
                full_detail = [.32, .09, .36, .82]  # no size-owning client: preserve compact width
                assert at(full_card), own()['bounds']
                assert len(wait_screen('+2 −0', '6 LOC · 5 src').strip().splitlines())==4
                assert action(script=True).get('already_open')  # one-shot script cannot close a registered card
                (repo/'new.js').write_text('one\n')
                wait_screen('+1 −0')  # periodic refresh while open
                old_bid, old_lid, pid = bid, lid, helper_pid()
                # README demo: both Enters go to the focused terminal, then the Rex shortcut closes it.
                press('enter', 'Language', bounds=full_detail)
                press('enter', '↵ details', bounds=full_card)
                assert window()['focused_block_id'] == bid
                shortcut_close()

                def helper_gone():
                    try:
                        os.kill(pid, 0)  # existence check, no signal delivered
                    except ProcessLookupError:
                        return True
                    return False
                eventually(helper_gone, description='closed helper exited')

                (repo/'new.js').write_text('one\ntwo\nthree\n')
                bid, lid = open_card(refresh=0)
                assert bid != old_bid and lid != old_lid
                assert at(full_card)
                press('enter', '7 LOC', '+3 −0', 'Language', 'Python', bounds=full_detail)
                press('d', 'sample-dep')
                press('p', 'sleep')
                assert 'Other /' not in capture()
                press('s', 'Other /', 'entire originating session')
                press('l', '7 LOC', '+3 −0', 'Language')
                cli('focus', '-s', sid, origin)  # simulate clicking back to the invoking pane
                shortcut_close()  # it can still close the expanded, now unfocused card

                # Keep one client connected so size reports have an actual owner.
                # The script changes PTY sizes; production Lua/Python alone write layer bounds.
                instance = json.loads(cli('api', 'call', 'server.status').stdout)['instance_id']
                garden = tmp/'garden'
                src = garden/'src'/'quite a long component name'
                src.mkdir(parents=True)
                (src/'garden.py').write_text('x\n'*10000)
                # Small language table fits in 44. The nested 10,000-LOC tree needs 47 for %LOC.
                for project, expected in [(repo, 44), (garden, 47)]:
                    fitted = cli('do', '-s', sid, '-b', origin, str(ROOT/'tests/probes/owned_width.lua'),
                                 'origin='+origin, 'window='+wid, 'instance='+instance, 'path='+str(project),
                                 'expected='+str(expected), '--json', timeout=24)
                    assert json.loads(fitted.stdout)['closed'] and window()['focused_block_id'] == origin

                # Leave the invoking block at bottom right in a nested split. The card
                # must center on that leaf, not the window or the tiled layer's root.
                for direction in ('left', 'above'):
                    cli('split', '-s', sid, '-b', origin, '--split='+direction, '--ratio', '50',
                        '--focus=false', '--shell=none', '--', '/bin/sleep', '120')
                bid, lid = open_card(script=True, refresh=0)
                split_card = [.57, .625, .36, .25]
                assert at(split_card), own()['bounds']
                assert action().get('already_open')  # registered action can't close a one-shot card
                assert window()['focused_block_id']==bid
                wait_screen('+3 −0')
                (repo/'new.js').write_text('one\ntwo\nthree\nfour\n')
                press('r', '+4 −0')
                press('enter', bounds=[.57,.5,.36,.5])
                press('escape', bounds=split_card)
                quit_card()

                # Zoom changes the visible rect without rewriting that split tree.
                cli('zoom', '-s', sid, origin, '--on')
                bid, lid = open_card(refresh=0)
                assert at(full_card), own()['bounds']
                assert window().get('tiled_zoomed_block_id') == origin
                wait_screen('+4 −0')
                # Even if minimized via Rex itself, the shortcut closes rather than restores.
                cli('api', 'call', '-s', sid, 'session.set_layer_state', json.dumps({'layer_id': lid, 'state': 'minimized'}))
                shortcut_close()
                (repo/'new.js').write_text('one\ntwo\nthree\nfour\nfive\n')
                # Unlike tiled zoom, floating zoom ends when the card takes focus.
                # Center over the float where it will actually be visible.
                float_bounds = [.125, .25, .25, .5]
                floated = json.loads(cli('api','call','-s',sid,'session.float_block',
                    json.dumps({'block_id': origin, 'bounds': float_bounds})).stdout)
                cli('zoom', '-s', sid, origin, '--on')
                assert window().get('zoomed_block_id') == origin
                bid, lid = open_card(refresh=0)
                assert at([.125, .375, .25, .25]), own()['bounds']
                assert window()['layers'][-1]['layer_id']==lid
                wait_screen('+5 −0')
                press('enter', bounds=float_bounds)
                cli('api','call','-s',sid,'session.resize_layer',
                    json.dumps({'layer_id': floated['layer_id'], 'bounds': [.5, .25, .25, .5]}))
                press('escape', bounds=[.5, .375, .25, .25])
                quit_card()
                old_lid, old_bid = lid, bid
                bid, lid = open_card()
                assert lid!=old_lid and bid!=old_bid and at([.5,.375,.25,.25])
                wait_screen('+5 −0')
                quit_card()
                assert len(view()['windows'])==2 and window()['focused_block_id']==origin
                print('PASS: Option+S closes the owned card (no minimized layer or helper), focused open, Enter expands and collapses without a click, focus returns on close, one-shot ownership, steady 44x4 compact grid through width/height changes, 44- and 47-column overviews through pane caps and recovery, centered placement, project LOC vs delta, detail and process scopes.')
            except Exception as e:
                if 'bid' in locals():print('Card screen:',cli('capture','-s',sid,'-b',bid,'--trim',check=False).stdout)
                if isinstance(e,subprocess.CalledProcessError):print('CLI stderr:',e.stderr)
                raise
            finally:
                server.terminate();server.wait(timeout=8)


if __name__=='__main__':main()
