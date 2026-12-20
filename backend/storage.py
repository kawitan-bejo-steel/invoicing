import json
import sqlite3
from contextlib import contextmanager


class Conflict(Exception):
    pass


class Store:
    def __init__(self, path, last_number):
        self.path = path
        self.last_number = last_number

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute('PRAGMA journal_mode = WAL')
            db.executescript("""
                CREATE TABLE IF NOT EXISTS customers (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    address TEXT NOT NULL,
                    archived INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS invoices (
                    id INTEGER PRIMARY KEY,
                    number TEXT NOT NULL UNIQUE,
                    date TEXT NOT NULL,
                    customer_id INTEGER REFERENCES customers(id),
                    buyer_name TEXT NOT NULL,
                    total INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    request_key TEXT UNIQUE,
                    request_body TEXT NOT NULL,
                    pdf BLOB
                );
                CREATE INDEX IF NOT EXISTS invoice_dates ON invoices(date DESC, id DESC);
            """)

    @staticmethod
    def customer(row):
        if row is None:
            return None
        return {**dict(row), 'address': json.loads(row['address']), 'archived': bool(row['archived'])}

    def customers(self, include_archived):
        with self.connection() as db:
            rows = db.execute(
                'SELECT * FROM customers WHERE archived = 0 OR ? ORDER BY name COLLATE NOCASE, id',
                (include_archived,),
            ).fetchall()
        return [self.customer(row) for row in rows]

    def get_customer(self, customer_id):
        with self.connection() as db:
            return self.customer(db.execute('SELECT * FROM customers WHERE id = ?', (customer_id,)).fetchone())

    def save_customer(self, customer, customer_id=None):
        values = (customer['name'], json.dumps(customer['address']))
        with self.connection() as db:
            if customer_id is None:
                customer_id = db.execute('INSERT INTO customers(name, address) VALUES (?, ?)', values).lastrowid
            else:
                db.execute('UPDATE customers SET name = ?, address = ? WHERE id = ?', (*values, customer_id))
            return self.customer(db.execute('SELECT * FROM customers WHERE id = ?', (customer_id,)).fetchone())

    def archive_customer(self, customer_id):
        with self.connection() as db:
            return db.execute('UPDATE customers SET archived = 1 WHERE id = ?', (customer_id,)).rowcount

    def reserve(self, invoice, issued, request_key):
        request_body = json.dumps(invoice, sort_keys=True, ensure_ascii=False)
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if request_key:
                row = db.execute('SELECT * FROM invoices WHERE request_key = ?', (request_key,)).fetchone()
                if row:
                    if row['request_body'] != request_body:
                        raise Conflict('Idempotency-Key sudah dipakai untuk data invoice yang berbeda.')
                    return row
            if invoice['customer_id'] is not None:
                customer = self.customer(db.execute(
                    'SELECT * FROM customers WHERE id = ? AND archived = 0', (invoice['customer_id'],)
                ).fetchone())
                if customer is None:
                    raise LookupError('Pelanggan aktif tidak ditemukan.')
                invoice = {**invoice, 'buyer': {'name': customer['name'], 'address': customer['address']}}
            sequence = db.execute('SELECT coalesce(max(id), 0) FROM invoices').fetchone()[0]
            sequence = max(sequence, self.last_number) + 1
            number = f'KBS {issued:%m.%y}.{sequence:04d}'
            invoice = {**invoice, 'number': number, 'date': issued.isoformat()}
            db.execute(
                """INSERT INTO invoices(id, number, date, customer_id, buyer_name, total, payload, request_key, request_body)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (sequence, number, invoice['date'], invoice['customer_id'], invoice['buyer']['name'],
                 invoice['total'], json.dumps(invoice, ensure_ascii=False), request_key, request_body),
            )
            return db.execute('SELECT * FROM invoices WHERE id = ?', (sequence,)).fetchone()

    def finalize(self, invoice_id, pdf):
        with self.connection() as db:
            db.execute('UPDATE invoices SET pdf = coalesce(pdf, ?) WHERE id = ?', (pdf, invoice_id))
            return db.execute('SELECT * FROM invoices WHERE id = ?', (invoice_id,)).fetchone()

    def get_invoice(self, invoice_id):
        with self.connection() as db:
            return db.execute('SELECT * FROM invoices WHERE id = ? AND pdf IS NOT NULL', (invoice_id,)).fetchone()

    def history(self, query, start, end, limit, offset):
        with self.connection() as db:
            rows = db.execute(
                """SELECT id, number, date, customer_id, buyer_name, total FROM invoices
                   WHERE pdf IS NOT NULL AND (instr(lower(number), lower(?)) > 0
                         OR instr(lower(buyer_name), lower(?)) > 0 OR ? = '')
                     AND date >= ? AND date <= ?
                   ORDER BY date DESC, id DESC LIMIT ? OFFSET ?""",
                (query, query, query, start or '0000-01-01', end or '9999-12-31', limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]
