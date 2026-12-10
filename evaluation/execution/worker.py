"""Offline processing worker. Executed in the agent image, never on the host."""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import traceback


def parse_resource(path, kind, selector):
    if kind == 'pdf':
        from pypdf import PdfReader
        reader = PdfReader(path)
        if not selector:
            return {'pages': len(reader.pages), 'hint': 'Use page:1 (physical page, one-based) or forms'}
        if selector == 'forms':
            return {k: str(v.get('/V', '')) for k, v in (reader.get_fields() or {}).items()}
        page = int(selector.removeprefix('page:'))
        if not 1 <= page <= len(reader.pages):
            raise ValueError('PDF page outside resource')
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            return {'page': page, 'pypdf_text': reader.pages[page - 1].extract_text(),
                    'layout_text': pdf.pages[page - 1].extract_text(layout=True),
                    'tables': pdf.pages[page - 1].extract_tables()}
    if kind == 'xlsx':
        import openpyxl
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            if not selector:
                return {'sheets': book.sheetnames, 'hint': 'Use sheet:SheetName or run_python for cell/range access'}
            sheet = book[selector.removeprefix('sheet:')]
            return {'sheet': sheet.title, 'rows': list(sheet.values)}
        finally:
            book.close()
    text = path.read_text(encoding='utf-8-sig', errors='replace')
    if kind == 'json':
        value = json.loads(text)
        pointer = selector.removeprefix('json:')
        if pointer:
            if not pointer.startswith('/'):
                raise ValueError('JSON Pointer must begin with /')
            for part in pointer[1:].split('/'):
                part = part.replace('~1', '/').replace('~0', '~')
                value = value[int(part)] if isinstance(value, list) else value[part]
        return value
    if kind == 'html':
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(text, 'html.parser')
        for tag in soup(['script', 'style', 'noscript']):
            tag.decompose()
        return soup.get_text('\n', strip=True)
    if kind == 'csv':
        return list(csv.reader(text.splitlines()))
    return text


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--request', default='/input/request.json')
    args = parser.parse_args()
    request = json.loads(Path(args.request).read_text())
    try:
        if request['operation'] == 'python':
            os.chdir('/work')
            code = Path('/input/code.py').read_text()
            exec(compile(code, '/input/code.py', 'exec'), {'__name__': '__main__', '__file__': '/input/code.py'})
            result = {'ok': True}
        elif request['operation'] == 'read':
            # Host supplies only a generated basename, never an arbitrary path.
            name = request['file']
            if Path(name).name != name:
                raise ValueError('Invalid resource filename')
            value = parse_resource(Path('/resources') / name, request['kind'], request['selector'])
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
            offset = request['offset']
            limit = request['limit']
            result = {'ok': True, 'content': text[offset:offset + limit], 'total_characters': len(text),
                      'next_offset': offset + limit if offset + limit < len(text) else None}
        else:
            raise ValueError('Unknown worker operation')
    except BaseException as exc:
        result = {'ok': False, 'error_type': type(exc).__name__, 'error': traceback.format_exc()[-8000:]}
    Path('/output/result.json').write_text(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    main()
