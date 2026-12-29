"""Reviewed literal correction; CLI dry-run unless --apply is given.
Corrects literal reviewed spellings in current products, never historical orders.
"""
import argparse
import sqlite3
import json
import re
from pathlib import Path
from datetime import datetime, timezone
PATTERNS=(
    (re.compile(r'(?i)(café 100% )árabe\b'),r'\1arábica'),
    (re.compile(r'(?i)(café 100% )arábico\b'),r'\1arábica'),
    (re.compile(r'(?i)\btorra media\b'),'torra média'),
    (re.compile(r'\bMaracuja\b'),'Maracujá'),
    (re.compile(r'\bRosè\b'),'Rosé'),
)
def corrected(value):
    for pattern,replacement in PATTERNS:
        value=pattern.sub(replacement,value)
    return value
def changes(db):
    for pid,name,description in db.execute('SELECT id,name,description FROM products'):
        before={'name':name,'description':description}
        after={k:corrected(v or '') for k,v in before.items()}
        if before!=after:yield pid,before,after
def apply_once(db, timestamp):
    # One-time audited correction of current catalog only. No historical row,
    # quantity, recipe, price, allergen, image, or payment is rewritten.
    marker='catalog_ortografia_20261228'
    if db.execute('SELECT 1 FROM settings WHERE key=?',(marker,)).fetchone():
        return 0
    rows=list(changes(db))
    for pid,before,after in rows:
        db.execute('UPDATE products SET name=?,description=? WHERE id=?',(after['name'],after['description'],pid))
        db.execute('INSERT INTO audit(actor,action,details,created_at) VALUES(?,?,?,?)',
                   ('Administração','revisão ortográfica',json.dumps({'id':pid,'before':before,'after':after},ensure_ascii=False),timestamp))
    db.execute('INSERT INTO settings(key,value) VALUES(?,?)',(marker,timestamp))
    return len(rows)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('db',type=Path)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    path=args.db.resolve(strict=True)
    with sqlite3.connect(path.as_uri()+('?mode=rw' if args.apply else '?mode=ro'),uri=True) as db:
        if args.apply: db.execute('BEGIN IMMEDIATE')
        for pid,before,after in changes(db):
            print(json.dumps({'id':pid,'before':before,'after':after},ensure_ascii=False))
            if args.apply:
                db.execute('UPDATE products SET name=?,description=? WHERE id=?',(after['name'],after['description'],pid))
                db.execute('INSERT INTO audit(actor,action,details,created_at) VALUES(?,?,?,?)',
                           ('Administração','revisão ortográfica',json.dumps({'id':pid,'before':before,'after':after},ensure_ascii=False),datetime.now(timezone.utc).isoformat()))
if __name__=='__main__':main()
