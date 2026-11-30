"""Rebuild the README media: python3 -B design/render_demo.py (macOS sips + FFmpeg)."""
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path
from string import Template
import subprocess
import sys
from tempfile import TemporaryDirectory

DESIGN = Path(__file__).resolve().parent
sys.path.insert(0, str(DESIGN.parent / 'lib'))
from codesnap.project import Overview
from codesnap.ui import footer
from codesnap.views import card, clean, clip, overview, title

FRAME_SVG = Template((DESIGN / 'demo-frame.svg.in').read_text(encoding='utf-8'))


# An illustrated four-file worktree, formatted by the same views as the live TUI.
def snapshot(reviewed=False):
    view = Overview()
    for name, lang, lines in [('src/harvest.ts', 'TypeScript', 10), ('src/lib/summary.ts', 'TypeScript', 5),
                              ('orchard.json', 'JSON', 8), ('README.md', 'Markdown', 3)]:
        source = lang == 'TypeScript'
        view.total.add(lines, source)
        view.languages[lang].add(lines, source)
        view.count_folder(Path(name), lines, source)
    return dict(repo='orchard', branch='main', git=True, project=view, base='2b302f3', initial=not reviewed,
                since=datetime(2026, 1, 1, 16).timestamp(), added=0 if reviewed else 9, removed=0 if reviewed else 2,
                new=int(not reviewed), modified=int(not reviewed), deleted=0, commits=0,
                packages={}, deps_changed=[], issues=[], touched=[])


@dataclass(frozen=True)
class Frame:
    key: str
    action: str
    delay: int  # GIF centiseconds
    expand: float = 0  # 0 = four-line snapshot, 1 = expanded in place
    reviewed: bool = False
    opacity: float = 1


def storyboard():
    # Start with the popup visible so paused previews also show what ⌥S does.
    yield Frame('⌥S', 'Open the snapshot', 255)
    for expand, delay in ((.25, 7), (.8, 8), (1, 300)):
        yield Frame('Enter', 'Expand the overview', delay, expand)
    for expand, delay in ((.75, 7), (.2, 8), (0, 160)):
        yield Frame('Esc', 'Return to the snapshot', delay, expand)
    yield Frame('m', 'Mark as reviewed', 295, reviewed=True)
    for alpha, delay in ((.7, 7), (.3, 7), (0, 180)):
        yield Frame('q', 'Return to Pi', delay, reviewed=True, opacity=alpha)


LIGHT = dict(page='#ffffff', pane='#f5f6fa', rail='#e5e8ef', bar='#edf0f5', selection='#d5dbe8',
             user='#e6eaf5', toolbg='#eaf0ed', tool='#376a58', edge='#c2c8d5', accent='#71619e',
             card='#fcfcff', ink='#41465d', muted='#59637a', shadow='#283049', sub='#313341')
DARK = dict(page='#0d1117', pane='#282b39', rail='#222531', bar='#252835', selection='#3b4054',
            user='#34394d', toolbg='#2c363b', tool='#9cc8b3', edge='#484e61', accent='#b1a4dd',
            card='#333748', ink='#d3dbf2', muted='#aab3c9', shadow='#080a10', sub='#373b4d')


def style(p):
    return ' '.join(f'.{role} {{ fill: {color}; }}' for role, color in p.items()) + (
        f' .rule {{ fill: none; stroke: {p["edge"]}; }} .icon {{ fill: none; stroke: {p["muted"]}; }}'
        f' .card {{ stroke: {p["accent"]}; }}'
    )


def popup(frame, snap):
    if not frame.opacity:
        return ''
    z = frame.expand
    w, h = 406 + 262*z, 156 + 158*z
    # Center in the Pi pane (x=144..856, y=44..410), not over the Rex sidebar.
    x, y = 500 - w/2, 227 - h/2
    header = 24
    font, step, inset = 20.5 - 5.5*z, 25.5 - 7*z, 20 - 4*z
    cols = int((w - 2*inset) / (.605*font))
    if z < .5:
        rows = card(snap, cols)
        rows[0] += '  ↵ details'
        bold, dim = {1}, set()
    else:
        body, headings = overview(snap, [], False, cols)
        count = int((h-header-22) / step) - 1  # body rows between the pinned title and footer
        rows = [title(snap), *body[:count], footer(True, len(body) > count, cols)]
        bold = {0, *(i+1 for i in headings.values() if i < count)}
        dim = {len(rows)-1}

    out = [f'<g id="codesnap-popup" transform="translate({x} {y})" opacity="{frame.opacity}">',
           f'<rect class="shadow" x="0" y="4" width="{w}" height="{h}" rx="7" opacity=".16"/>',
           f'<rect class="card" width="{w}" height="{h}" rx="7"/>',
           f'<path class="rule" d="M1 {header}.5H{w-1}"/>',
           '<text class="accent" x="13" y="17" font-family="Helvetica Neue, Helvetica, sans-serif" '
           'font-size="13" font-weight="600">codeSnap</text>']
    baseline = header + (h - header - (len(rows)-1)*step)/2 + font*.34
    for i, row in enumerate(rows):
        # CoreSVG collapses runs of ordinary spaces even in monospace table cells.
        value = escape(clip(clean(row), cols)).replace(' ', '\u00a0')
        out.append(f'<text class="{"muted" if i in dim else "ink"}" x="{inset}" y="{baseline+i*step:.2f}" '
                   f'font-family="Menlo, monospace" font-size="{font}" font-weight="{700 if i in bold else 400}">{value}</text>')
    return '\n'.join([*out, '</g>'])


def scene(frame, snap, palette, adaptive=False):
    css = style(palette)
    if adaptive:
        css += f' @media (prefers-color-scheme: dark) {{ {style(DARK)} }}'
    caption_w = 34 + len(f'{frame.key}  ·  {frame.action}')*8.6
    return FRAME_SVG.substitute(palette=css, popup=popup(frame, snap), caret_opacity=1-frame.opacity,
                                caption_x=f'{432-caption_w/2:.1f}', caption_width=f'{caption_w:.1f}',
                                key=escape(frame.key), action=escape(frame.action))


def render():
    frames = list(storyboard())
    snaps = {reviewed: snapshot(reviewed) for reviewed in (False, True)}
    with TemporaryDirectory() as directory:
        tmp = Path(directory)
        for filename, palette in [('codesnap-demo.gif', LIGHT), ('codesnap-demo-dark.gif', DARK)]:
            sequence = []
            for i, frame in enumerate(frames):
                svg = tmp / 'frame.svg'
                svg.write_text(scene(frame, snaps[frame.reviewed], palette), encoding='utf-8')
                png = f'{i:02}.png'
                subprocess.run(['sips', '-s', 'format', 'png', svg, '--out', tmp/png], check=True, stdout=subprocess.DEVNULL)
                sequence.extend([f'file {png}', 'option framerate 100', f'duration {frame.delay/100:.2f}'])
            (tmp/'frames.txt').write_text('\n'.join(sequence) + '\n')
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', 'frames.txt',
                            '-filter_complex', 'split[a][b];[a]palettegen[p];[b][p]paletteuse=dither=none',
                            '-fps_mode', 'vfr', '-loop', '0', '-final_delay', str(frames[-1].delay), filename],
                           cwd=tmp, check=True)
        still = 'codesnap-still.svg'
        (tmp/still).write_text(scene(frames[0], snaps[False], LIGHT, adaptive=True), encoding='utf-8')
        for name in ('codesnap-demo.gif', 'codesnap-demo-dark.gif', still):
            (DESIGN/name).write_bytes((tmp/name).read_bytes())


if __name__ == '__main__':
    render()
