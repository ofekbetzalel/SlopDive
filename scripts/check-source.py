"""Check project text and pinned assets without printing matched content."""
import argparse
import ast
import hashlib
import json
import re
import runpy
from pathlib import Path
import subprocess
import sys
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
PACK = runpy.run_path(str(ROOT / 'scripts/mabel-pack.py'))
MABEL = Path('assets/mabel')
ICON = Path('assets/slopdive.png')
ICON_SHA256 = '8109965b2971304443b45a363972074967c64cdd7fa9917283dc59846098aad1'
# Six unmodified files and the license from the npm package mathjax 3.2.2.
MATHJAX = Path('src/scripts/skydive-linux/mathjax')
MATHJAX_FILES = {
    'LICENSE': 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30',
    'core.js': '44d9c29f77d89537e024d165e2c0d7e981a98d75ed53b6c236fac899ed631abb',
    'liteDOM.js': '30e7d3f231e5c86b0c6ecdc283e5b6f2a46d6ddee140745a050bd5ccfe62b3ef',
    'startup.js': '84f4ec49041b12a6dadc5d1689babc80f417435cfcbd890ec712e374152bbb88',
    'svg-font.js': '6afb8e7f4f7f19255c4b111f4a00c06716b70ea9b977516127c054e7799d2da4',
    'svg.js': '6fdee599b240851fd27b31017e1a18802d99743ac4fae8204998997176647609',
    'tex-full.js': 'de76b151355304bde8217d8056264d9c2bec2f47acb7ffd4d142cbe14f5b0035',
}
FORMATS = {'.py','.js','.mjs','.cjs','.mts','.cc','.rs','.md','.json','.sha256','.sh','.yml','.yaml'}
SPECIAL = {'.gitignore','LICENSE','dev','run','run-native-abi','run-native-video','open-voice','slopdive','CODEOWNERS'}
BLOCKED = {'node_modules','.git','.env','.codex','dist','build','target','__pycache__',
           'auth.json','channels.json','canary-profile','stable-profile','credentials.json','secrets.json'}
# Reference paths inside fixtures are deliberate. Local developer paths are not.
PATTERNS = {
    'home or mounted volume':r'/(?:Users|Volumes|media|mnt)/[^\s"<>]+|/home/(?!(?:trial|user|test|example|nonexistent)(?:/|\b))[\w.-]+',
    'private key':r'-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----',
    'token':r'(?:\bsk-[\w-]{32,}|Bearer\s+[a-zA-Z0-9_.-]{30,}|gh[pousr]_[a-zA-Z0-9]{28,}|eyJ[\w-]{18,}\.[\w-]{18,}\.[\w-]+)',
    'session reference':r'(?:codex|chatgpt)://(?:threads?|conversation)/[a-f0-9-]{12,}',
    'address':r'(?<!\w)[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}(?!\w)',
}


def issues(path, data):
    if set(path.parts) & BLOCKED or path.name.startswith('.env'):
        yield 'local state or build output'
    if path == ICON:
        if hashlib.sha256(data).hexdigest() != ICON_SHA256:
            yield 'unexpected Slopdive icon'
        return
    if path.is_relative_to(MATHJAX):
        if hashlib.sha256(data).hexdigest() != MATHJAX_FILES.get(path.relative_to(MATHJAX).as_posix()):
            yield 'unapproved or modified MathJax file'
        return
    if path.is_relative_to(MABEL):
        try:
            PACK['verify_member'](path.relative_to(MABEL).as_posix(), data)
        except ValueError:
            yield 'unapproved or modified Mabel file'
            return
        if path.suffix not in ('.txt', '.json'):
            return
    elif path.suffix not in FORMATS and path.name not in SPECIAL:
        yield 'unapproved file type'
    if b'\x00' in data or len(data)>512*1024:
        yield 'binary or oversized source'
        return
    try:
        text=data.decode()
    except UnicodeDecodeError:
        yield 'expected UTF-8'
        return
    for kind,regex in PATTERNS.items():
        for match in re.finditer(regex,text):
            if kind=='address' and (match.group().endswith('.invalid') or
                    (path.as_posix()=='package.json' and 'author' in text[text.rfind('\n',0,match.start())+1:match.start()])):
                continue
            yield f'{kind} on line {text.count(chr(10),0,match.start())+1}'
    if path.suffix=='.py':
        ast.parse(text)
    if path.suffix=='.json':
        json.loads(text)
    if path.suffix=='.md':
        for link in re.findall(r'\]\(([^)\s]+)\)',text):
            target=unquote(link.split('#')[0])
            if not target or target.startswith(('https://','http://','mailto:')):
                continue
            local=(ROOT/path.parent/target).resolve()
            if not local.is_relative_to(ROOT) or not local.exists():
                yield 'unresolved documentation link'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--export',action='store_true',help='scan an extracted source tree without Git')
    args=parser.parse_args()
    if args.export:
        paths=[p.relative_to(ROOT) for p in ROOT.rglob('*') if p.is_symlink() or not p.is_dir()]
    else:
        raw=subprocess.check_output(['git','ls-files','-z'],cwd=ROOT)
        paths=[Path(p.decode()) for p in raw.split(b'\0') if p]
    failed=False
    if not {MATHJAX/name for name in MATHJAX_FILES}.issubset(paths):
        print('Missing tracked MathJax files',file=sys.stderr)
        failed=True
    if ICON not in paths:
        print('Missing tracked Slopdive icon',file=sys.stderr)
        failed=True
    if not {MABEL/name for name in PACK['FILES']}.issubset(paths):
        print('Missing tracked Mabel assets',file=sys.stderr)
        failed=True
    for rel in paths:
        path=ROOT/rel
        try:
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(ROOT):
                errors=['link or missing file']
            else:
                errors=list(issues(rel,path.read_bytes()))
        except (OSError,ValueError,SyntaxError) as error:
            errors=[type(error).__name__]
        for problem in errors:
            print(rel.as_posix(),problem,file=sys.stderr)
            failed=True
    if failed or not paths:
        sys.exit(1)
    print(f'Checked {len(paths)} source files, local documentation links and privacy patterns.')


if __name__=='__main__':
    main()
