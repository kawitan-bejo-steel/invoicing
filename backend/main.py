import json
import logging
import os
import secrets
import subprocess
from contextlib import asynccontextmanager
from datetime import date as Date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .pdf import InvoiceLayoutError, render_pdf
from .storage import Conflict, Store

LOG = logging.getLogger(__name__)
store = Store(Path(os.getenv('INVOICE_DB', 'data/invoices.sqlite3')), int(os.getenv('INVOICE_LAST_NUMBER', '2319')))
password = os.getenv('INVOICE_PASSWORD', '')
username = os.getenv('INVOICE_USERNAME', 'admin')
basic = HTTPBasic(auto_error=False)


def authorize(credentials: Annotated[HTTPBasicCredentials | None, Depends(basic)]):
    if not password:
        return
    if credentials:
        user_matches = secrets.compare_digest(credentials.username.encode(), username.encode())
        password_matches = secrets.compare_digest(credentials.password.encode(), password.encode())
        if user_matches and password_matches:
            return
    raise HTTPException(401, 'Masuk untuk mengakses dashboard.', headers={'WWW-Authenticate': 'Basic realm="KBS Invoice"'})


@asynccontextmanager
async def lifespan(app):
    store.initialize()
    yield


app = FastAPI(title='Kawitan Bejo Steel Invoicing', lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
protected = [Depends(authorize)]


def require_json(request: Request):
    if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
        raise HTTPException(415, 'Gunakan Content-Type: application/json.')


json_protected = [*protected, Depends(require_json)]


def printable(value: str) -> str:
    value = value.translate(str.maketrans({'\u2013': '-', '\u2014': '-', '\u2019': "'", '\u2018': "'", '\u201c': '"', '\u201d': '"'}))
    if any(not char.isprintable() or ord(char) > 255 for char in value):
        raise ValueError('Gunakan huruf Latin, angka, dan tanda baca yang didukung.')
    return value


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120), AfterValidator(printable)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=45), AfterValidator(printable)]
Unit = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8), AfterValidator(printable)]


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Buyer(Model):
    name: Text
    address: list[Text] = Field(default_factory=list, max_length=3)


class Item(Model):
    name: Text
    quantity: Decimal = Field(gt=0, le=999999, max_digits=9, decimal_places=3)
    unit: Unit
    unit_price: int = Field(ge=0, le=999999999, strict=True)


class Invoice(Model):
    date: Date | None = None
    customer_id: int | None = Field(default=None, gt=0, strict=True)
    buyer: Buyer | None = None
    items: list[Item] = Field(min_length=1, max_length=4)
    tax_rate: Decimal = Field(default=Decimal(0), ge=0, le=100, decimal_places=2)
    po_number: ShortText | None = None
    delivery_number: ShortText | None = None

    @model_validator(mode='after')
    def buyer_source(self):
        if (self.customer_id is None) == (self.buyer is None):
            raise ValueError('Isi data pembeli manual atau pilih satu pelanggan CRM.')
        return self


def rounded(value):
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def invoice_data(invoice):
    data = invoice.model_dump(mode='json')
    for item, line in zip(invoice.items, data['items']):
        line['quantity'] = format(item.quantity.normalize(), 'f').replace('.', ',')
        line['amount'] = rounded(item.quantity * item.unit_price)
    data['tax_rate'] = format(invoice.tax_rate.normalize(), 'f').replace('.', ',')
    data['subtotal'] = sum(line['amount'] for line in data['items'])
    data['tax'] = rounded(data['subtotal'] * invoice.tax_rate / 100)
    data['total'] = data['subtotal'] + data['tax']
    return data


def required(value, message):
    if not value:
        raise HTTPException(404, message)
    return value


def pdf_response(row):
    filename = row['number'].replace(' ', '-')
    return Response(row['pdf'], media_type='application/pdf', headers={
        'Content-Disposition': f'inline; filename="{filename}.pdf"',
        'Cache-Control': 'no-store',
    })


@app.get('/health')
def health():
    return {'status': 'ok'}


@app.get('/openapi.json', include_in_schema=False, dependencies=protected)
def openapi():
    return JSONResponse(app.openapi())


@app.get('/', include_in_schema=False, dependencies=protected)
def dashboard():
    return FileResponse(Path(__file__).with_name('dashboard.html'), headers={'Cache-Control': 'no-store'})


@app.get('/api/customers', dependencies=protected)
def customers(include_archived: bool = False):
    return store.customers(include_archived)


@app.post('/api/customers', status_code=201, dependencies=json_protected)
def create_customer(buyer: Buyer):
    return store.save_customer(buyer.model_dump())


@app.get('/api/customers/{customer_id}', dependencies=protected)
def get_customer(customer_id: int):
    return required(store.get_customer(customer_id), 'Pelanggan tidak ditemukan.')


@app.put('/api/customers/{customer_id}', dependencies=json_protected)
def update_customer(customer_id: int, buyer: Buyer):
    return required(store.save_customer(buyer.model_dump(), customer_id), 'Pelanggan tidak ditemukan.')


@app.delete('/api/customers/{customer_id}', status_code=204, dependencies=protected)
def archive_customer(customer_id: int):
    required(store.archive_customer(customer_id), 'Pelanggan tidak ditemukan.')


@app.post('/api/invoices/pdf', response_class=Response, dependencies=json_protected,
          responses={200: {'content': {'application/pdf': {}}}})
def create_invoice(invoice: Invoice, idempotency_key: Annotated[str | None, Header(min_length=1, max_length=128)] = None):
    issued = invoice.date or datetime.now(ZoneInfo('Asia/Jakarta')).date()
    try:
        row = store.reserve(invoice_data(invoice), issued, idempotency_key)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    if row['pdf'] is None:
        try:
            pdf = render_pdf(json.loads(row['payload']))
        except InvoiceLayoutError as exc:
            raise HTTPException(422, str(exc)) from exc
        except (OSError, subprocess.SubprocessError) as exc:
            LOG.error('PDF renderer failed for invoice %s (%s)', row['number'], type(exc).__name__)
            raise HTTPException(503, 'Pembuatan PDF gagal. Coba lagi dengan data dan Idempotency-Key yang sama.') from exc
        row = store.finalize(row['id'], pdf)
    return pdf_response(row)


@app.get('/api/invoices', dependencies=protected)
def history(q: Annotated[str, Query(max_length=120)] = '', start: Date | None = None, end: Date | None = None,
            limit: Annotated[int, Query(ge=1, le=100)] = 25, offset: Annotated[int, Query(ge=0)] = 0):
    if start and end and start > end:
        raise HTTPException(422, 'Tanggal awal harus sebelum atau sama dengan tanggal akhir.')
    return store.history(q.strip(), start.isoformat() if start else None, end.isoformat() if end else None, limit, offset)


@app.get('/api/invoices/{invoice_id}/pdf', response_class=Response, dependencies=protected,
         responses={200: {'content': {'application/pdf': {}}}})
def invoice_pdf(invoice_id: int):
    return pdf_response(required(store.get_invoice(invoice_id), 'Invoice tidak ditemukan.'))

