import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
MONTHS = 'Januari Februari Maret April Mei Juni Juli Agustus September Oktober November Desember'.split()
DIGITS = 'nol satu dua tiga empat lima enam tujuh delapan sembilan sepuluh sebelas'.split()
ESCAPES = dict(zip(r'&%$#_{}', (r'\&', r'\%', r'\$', r'\#', r'\_', r'\{', r'\}')))
ESCAPES.update({'\\': r'\textbackslash{}', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'})


def rupiah(value):
    return f'{value:,}'.replace(',', '.')


def terbilang(value):
    if value < 12:
        return DIGITS[value]
    if value < 20:
        return terbilang(value - 10) + ' belas'
    for divisor, name, singular in (
        (10**12, 'triliun', None), (10**9, 'miliar', None), (10**6, 'juta', None),
        (1000, 'ribu', 'seribu'), (100, 'ratus', 'seratus'), (10, 'puluh', None),
    ):
        if value >= divisor:
            count, remainder = divmod(value, divisor)
            prefix = singular if count == 1 and singular else f'{terbilang(count)} {name}'
            return prefix + (' ' + terbilang(remainder) if remainder else '')


def escape(value):
    return ''.join(ESCAPES.get(char, char) for char in value)


def render_source(invoice):
    from datetime import date

    issued = date.fromisoformat(invoice['date'])
    customer = invoice['buyer']
    address = customer['address'] + [''] * 3
    values = {
        'logoPath': 'logo.png',
        'tglDoc': f'{issued.day} {MONTHS[issued.month - 1]} {issued.year}',
        'noPO': invoice['po_number'] or '-',
        'noSJ': invoice['delivery_number'] or '-',
        'noInv': invoice['number'],
        'kepada': customer['name'],
        'alamatBarisSatu': address[0],
        'alamatBarisDua': address[1],
        'alamatBarisTiga': address[2],
        'subtotalRp': rupiah(invoice['subtotal']),
        'dppRp': rupiah(invoice['subtotal']),
        'labelPpn': f"PPN {invoice['tax_rate']}%",
        'ppnRp': rupiah(invoice['tax']),
        'totalRp': rupiah(invoice['total']),
        'terbilangText': (terbilang(invoice['total']) + ' rupiah').upper(),
    }
    template = (ROOT / 'templates' / 'template_invoice.tex').read_text(encoding='utf-8')
    template = re.sub(
        r'^\\newcommand\{\\(\w+)\}\{[^\n]*?\}(?:[^\S\n]*%[^\n]*)?$',
        lambda match: '\\newcommand{\\' + match[1] + '}{' + escape(values[match[1]]) + '}'
        if match[1] in values else match[0],
        template,
        flags=re.M,
    )
    rows = []
    for index, item in enumerate(invoice['items'], 1):
        rows.append(
            f"  {index} & {escape(item['name'])} & {item['quantity']} {escape(item['unit'])}"
            f" & Rp \\hfill {rupiah(item['unit_price'])} & Rp \\hfill {rupiah(item['amount'])}"
            + r' \tabularnewline' + '\n  \\hline\n'
        )
    for _ in range(len(rows), 4):
        rows.append('  & & & & \\tabularnewline\n  \\hline\n')
    start = template.index('  1 & Nama Barang')
    end = template.index(r'\end{tabularx}', start)
    return template[:start] + ''.join(rows) + template[end:]


class InvoiceLayoutError(Exception):
    pass


def render_pdf(invoice):
    with TemporaryDirectory(prefix='kbs-invoice-') as directory:
        work = Path(directory)
        shutil.copyfile(ROOT / 'assets' / 'logo.png', work / 'logo.png')
        (work / 'invoice.tex').write_text(render_source(invoice), encoding='utf-8')
        result = subprocess.run(
            ['pdflatex', '-no-shell-escape', '-interaction=nonstopmode', '-halt-on-error', 'invoice.tex'],
            cwd=work, capture_output=True, timeout=25, check=True,
        )
        if not re.search(rb'\(1 page,', result.stdout):
            raise InvoiceLayoutError('Isi invoice melebihi satu halaman. Ringkas nama atau alamat.')
        return (work / 'invoice.pdf').read_bytes()
