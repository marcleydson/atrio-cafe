"""Private print-only raster receipts for 80 mm thermal printers.

The original catalog/logo and all recorded transactions are unchanged.
A page is generated in memory, never cached or written to the persistent disk.
"""
import base64
from io import BytesIO
from pathlib import Path
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont

WIDTH=576  # 72 mm x 8 dots/mm (203 dpi)
PAD=18
MAX_HEIGHT=1440  # 180 mm sections; a long receipt is rendered in sections
ASSETS=Path(__file__).resolve().parent/'static'

@lru_cache(maxsize=8)
def font(size, bold=False):
    return ImageFont.truetype(str(ASSETS/'fonts'/('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf')),size)

@lru_cache(maxsize=1)
def logo():
    with Image.open(ASSETS/'logo-termica.png') as original:
        return original.convert('L')

def lines(value,width,f):
    """Wrap by actual glyph width, including unbroken long identifiers."""
    text=str(value or '')
    result=[]
    for paragraph in text.splitlines() or ['']:
        row=''
        for word in paragraph.split():
            candidate=(row+' '+word).strip()
            if f.getlength(candidate)<=width:
                row=candidate
                continue
            if row:result.append(row);row=''
            while f.getlength(word)>width:
                take=1
                while take<len(word) and f.getlength(word[:take+1])<=width:
                    take+=1
                result.append(word[:take])
                word=word[take:]
            row=word
        result.append(row)
    return result

def render(kind, tab, items, payments, total, received, details, customer, document_date, money, timestamp):
    receipt=kind=='recibo'
    heading='Recibo de pagamento' if receipt else 'Comprovante de consumação'
    blocks=[]
    def paragraph(value,size=22,bold=False,center=False,indent=0):
        f=font(size,bold)
        for line in lines(value,WIDTH-2*PAD-indent,f):
            blocks.append(('text',size+7,line,f,center,indent))
    def rule():
        blocks.append(('rule',15))
    def gap(height=10):
        blocks.append(('gap',height))
    blocks.append(('logo',logo().height+12))
    paragraph(heading,26,True,True)
    if details.get('issuer_id'):paragraph('CNPJ: '+details['issuer_id'])
    place=('Estúdio - '+str(tab['studio_location'] or '')) if tab['table_no']<0 else 'Mesa '+str(tab['table_no'])
    paragraph(f"Comanda nº {tab['id']} - {place}",23,True)
    paragraph(timestamp(document_date if receipt else tab['opened_at']))
    if customer:paragraph('Cliente: '+customer)
    if receipt:
        payer=details.get('payer','')
        paragraph('Recebemos'+(' de '+payer if payer else '')+' o valor de '+money(received)+' referente à consumação abaixo.')
        if details.get('payer_id'):paragraph('CPF/CNPJ do pagador: '+details['payer_id'])
    rule()
    paragraph('ITEM / VALOR',22,True)
    for item in items:
        value=money(item['qty']*item['unit_price'])
        desc=f"{item['qty']} x {item['product_name']}"
        f=font(23)
        bf=font(23,True)
        # Reserve actual price width. Long amounts fall back to their own row.
        price_width=bf.getlength(value)
        width=int(WIDTH-2*PAD-price_width-20)
        if width>=130:
            wrapped=lines(desc,width,f)
            for n,line in enumerate(wrapped):
                blocks.append(('item',31,line,value if n==0 else '',f,bf))
        else:
            paragraph(desc,23)
            paragraph(value,23,True)
        if item['customization']:
            paragraph(item['customization'],20,False,False,18)
        discount=item['line_discount'] if 'line_discount' in item.keys() else 0
        if discount:paragraph('Abatimento: -'+money(discount),20,False,False,18)
        gap(5)
    rule()
    paragraph('Total da consumação: '+money(total),26,True)
    if receipt:
        for payment in payments:
            paragraph(str(payment['method'])+': '+money(payment['amount']))
        gap(85)
        rule()
        paragraph('Assinatura do responsável',21,False,True)
    else:
        paragraph('Pago: '+money(received),22)
        paragraph('Saldo: '+money(total-received),24,True)
    gap(8)
    paragraph('Documento não fiscal',20,False,True)
    pages=[]
    current=[]
    used=PAD
    for block in blocks:
        height=block[1]
        if current and used+height+PAD>MAX_HEIGHT:
            pages.append(current);current=[];used=PAD
        current.append(block);used+=height
    if current:pages.append(current)
    result=[]
    for page in pages:
        image=Image.new('L',(WIDTH,2*PAD+sum(b[1] for b in page)),255)
        d=ImageDraw.Draw(image)
        y=PAD
        for b in page:
            typ,h,*rest=b
            if typ=='logo':
                image.paste(logo(),((WIDTH-logo().width)//2,y))
            elif typ=='rule':
                d.line((PAD,y+6,WIDTH-PAD,y+6),fill=0,width=2)
            elif typ=='text':
                line,f,center,indent=rest
                x=(WIDTH-f.getlength(line))/2 if center else PAD+indent
                d.text((int(x),y),line,fill=0,font=f,anchor='lt')
            elif typ=='item':
                desc,value,f,bf=rest
                d.text((PAD,y),desc,fill=0,font=f,anchor='lt')
                if value:d.text((WIDTH-PAD,y),value,fill=0,font=bf,anchor='rt')
            y+=h
        # 1-bit black ink on white, no dependence on Windows glyph rendering.
        mono=image.point(lambda p:0 if p<170 else 255,'1')
        out=BytesIO()
        mono.save(out,format='PNG',dpi=(203,203),optimize=True)
        result.append('data:image/png;base64,'+base64.b64encode(out.getvalue()).decode('ascii'))
    return result


def plain_text(kind,tab,items,payments,total,received,details,customer,document_date,money,timestamp,columns=42):
    """Optional ASCII text for a legacy printer set to text-only."""
    import textwrap
    import unicodedata
    receipt=kind=='recibo'
    def ascii_text(value):
        return ''.join(ch for ch in unicodedata.normalize('NFKD',str(value or '')) if not unicodedata.combining(ch)).encode('ascii','replace').decode('ascii').replace('\r',' ').replace('\t',' ')
    result=['ATRIO CAFE'.center(columns),'-'*columns]
    def add(value):
        result.extend(textwrap.wrap(ascii_text(value),width=columns,break_long_words=True,break_on_hyphens=False) or [''])
    add('Recibo de pagamento' if receipt else 'Comprovante de consumacao')
    place=('Estudio - '+str(tab['studio_location'] or '')) if tab['table_no']<0 else 'Mesa '+str(tab['table_no'])
    add('Comanda n. '+str(tab['id'])+' - '+place)
    add(timestamp(document_date if receipt else tab['opened_at']))
    if customer:add('Cliente: '+customer)
    if details.get('issuer_id'):add('CNPJ: '+details['issuer_id'])
    if receipt:
        add('Recebemos'+(' de '+details['payer'] if details.get('payer') else '')+' o valor de '+money(received)+' referente a consumacao abaixo.')
        if details.get('payer_id'):add('CPF/CNPJ do pagador: '+details['payer_id'])
    result.append('-'*columns)
    result.append('ITEM'.ljust(columns-5)+'VALOR')
    for item in items:
        amount=money(item['qty']*item['unit_price'])
        width=max(10,columns-len(amount)-1)
        words=textwrap.wrap(ascii_text(f"{item['qty']} x {item['product_name']}"),width=width,break_long_words=True,break_on_hyphens=False) or ['']
        if width+len(amount)+1<=columns:
            result.append(words[0].ljust(columns-len(amount))+amount)
            result.extend(words[1:])
        else:
            for line in words:add(line)
            add(amount)
        if item['customization']:add('    '+str(item['customization']))
        discount=item['line_discount'] if 'line_discount' in item.keys() else 0
        if discount:add('    Abatimento: -'+money(discount))
    result.append('-'*columns)
    add('Total da consumacao: '+money(total))
    if receipt:
        for payment in payments:add(str(payment['method'])+': '+money(payment['amount']))
        result.extend(['','_'*columns])
        add('Assinatura do responsavel')
    else:
        add('Pago: '+money(received))
        add('Saldo: '+money(total-received))
    add('Documento nao fiscal')
    return '\n'.join(result)
