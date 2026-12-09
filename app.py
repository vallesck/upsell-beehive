import os, time, hmac, hashlib, secrets, sqlite3, json, base64, io, ipaddress, re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse
import requests, qrcode
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ROOT=Path(__file__).resolve().parent
DB=os.getenv('UPSELL_DB',str(ROOT/'payments.sqlite3'))
AMOUNT=2490
TITLE='Buquê de rosas vermelhas com bombons'
BASE='https://api.conta.paybeehive.com.br/v1'
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)

def config():
    key=os.getenv('BEEHIVE_SECRET_KEY',''); secret=os.getenv('UPSELL_SIGNING_SECRET','')
    public=os.getenv('PUBLIC_URL','https://upsellbellamour.vercel.app').rstrip('/'); shop=os.getenv('SHOP_URL',public).rstrip('/')
    if not key or len(secret)<32 or any(urlparse(x).scheme!='https' or not urlparse(x).netloc for x in (public,shop)):
        raise HTTPException(503,'Servidor de pagamento ainda não configurado.')
    return key,secret,public,shop

SCHEMA = """CREATE TABLE IF NOT EXISTS payments (
    main_id TEXT PRIMARY KEY, ref TEXT UNIQUE NOT NULL, tx_id TEXT UNIQUE,
    state TEXT NOT NULL, code TEXT, updated DOUBLE PRECISION NOT NULL)"""

class PostgresConnection:
    def __init__(self, conn): self.conn=conn
    def execute(self, sql, params=()):
        if sql.startswith('INSERT OR IGNORE INTO'):
            sql=sql.replace('INSERT OR IGNORE INTO','INSERT INTO',1)+' ON CONFLICT (main_id) DO NOTHING'
        return self.conn.execute(sql.replace('?','%s'),params)

@contextmanager
def db():
    url=os.getenv('DATABASE_URL') or os.getenv('POSTGRES_URL') or ''
    if url:
        import psycopg
        from psycopg.rows import dict_row
        try:
            with psycopg.connect(url,connect_timeout=5,row_factory=dict_row) as conn:
                # Serializa a criação da tabela entre instâncias que iniciam simultaneamente.
                conn.execute('SELECT pg_advisory_xact_lock(24902490)')
                conn.execute(SCHEMA)
                conn.commit()
                yield PostgresConnection(conn)
        except psycopg.Error:
            raise HTTPException(503,'Banco de pagamentos temporariamente indisponível.')
        return
    if os.getenv('VERCEL'):
        raise HTTPException(503,'Banco de pagamentos ainda não configurado.')
    c=sqlite3.connect(DB,timeout=10); c.row_factory=sqlite3.Row
    try:
        c.execute(SCHEMA)
        yield c; c.commit()
    finally: c.close()

def api(method,path,payload=None):
    key,*_=config()
    scheme='Basic'
    auth=base64.b64encode((key+':x').encode()).decode()
    try:
        r=requests.request(method,BASE+path,json=payload,headers={'Authorization':scheme+' '+auth,'Accept':'application/json'},timeout=(5,20),allow_redirects=False)
    except requests.RequestException as exc:
        print('beehive request failed: '+type(exc).__name__,flush=True)
        raise HTTPException(502,'Não foi possível consultar a operadora.')
    # Registra apenas status e formato, nunca credenciais, CPF ou corpo completo.
    print('beehive '+method+' '+('/transactions/:id' if path.startswith('/transactions/') else path)+' HTTP '+str(r.status_code),flush=True)
    if not r.ok:
        if r.status_code in (401,403): raise HTTPException(503,'Beehive: credencial não autorizada ('+str(r.status_code)+').')
        if r.status_code in (400,422): raise HTTPException(422,'Beehive: os dados da cobrança foram rejeitados ('+str(r.status_code)+'). Confira os dados e contate o suporte.')
        if r.status_code==429: raise HTTPException(503,'Beehive: limite de solicitações atingido.')
        raise HTTPException(502,'Beehive: erro HTTP '+str(r.status_code)+'. Consulte o painel antes de repetir a cobrança.')
    try: result=r.json()
    except ValueError: raise HTTPException(502,'Resposta inválida da operadora.')
    if not isinstance(result,dict): raise HTTPException(502,'Resposta inválida da operadora.')
    return result

def valid_id(value):
    if not re.fullmatch(r'[0-9]{1,20}',str(value)): raise HTTPException(400,'Identificador inválido.')
    return str(value)

def signature(value):
    _,secret,*_=config()
    return hmac.new(secret.encode(),value.encode(),hashlib.sha256).hexdigest()

def issue_token(main_id):
    main_id=valid_id(main_id); main=api('GET','/transactions/'+main_id)
    if main.get('status')!='paid' or str(main.get('id'))!=main_id or str(main.get('externalRef','')).startswith(('upsell-','direct-')):
        raise HTTPException(403,'Pedido principal não elegível.')
    value=main_id+'.'+str(int(time.time())+86400)
    return value+'.'+signature(value)

def authorize(request):
    token=request.headers.get('X-Upsell-Token','')
    try:
        mid,exp,sig=token.split('.'); valid_id(mid)
        if int(exp)<time.time() or not hmac.compare_digest(sig,signature(mid+'.'+exp)): raise ValueError()
    except (ValueError,TypeError): raise HTTPException(403,'Link do pedido inválido ou expirado.')
    return mid

def get_main(mid):
    t=api('GET','/transactions/'+mid)
    if str(t.get('id'))!=mid or t.get('status')!='paid' or str(t.get('externalRef','')).startswith(('upsell-','direct-')):
        raise HTTPException(403,'Pedido principal não elegível.')
    return t

def code_from(t):
    pix=t.get('pix'); candidates=[t.get('qrCode')]
    if isinstance(pix,dict): candidates += [pix.get(k) for k in ('qrCode','qrcode','copyPaste','copyAndPaste','emv','brCode','code','payload')]
    if isinstance(pix,str):
        candidates.append(pix)
        try:
            obj=json.loads(pix)
            if isinstance(obj,dict): candidates += [obj.get(k) for k in ('qrCode','qrcode','copyPaste','copyAndPaste','emv','brCode','code','payload')]
        except ValueError: pass
    return next((v.strip() for v in candidates if isinstance(v,str) and v.strip().startswith('000201') and len(v)<4096),None)

def verify(t, ref):
    if t.get('amount')!=AMOUNT or t.get('paymentMethod')!='pix' or t.get('externalRef')!=ref:
        raise HTTPException(502,'Não foi possível verificar os dados da cobrança.')
    return valid_id(t.get('id'))

def save_tx(t,ref):
    tid=verify(t,ref); state=str(t.get('status','unknown')); code=code_from(t)
    with db() as c:
        c.execute('UPDATE payments SET tx_id=?,state=?,code=COALESCE(?,code),updated=? WHERE ref=?',(tid,state,code,time.time(),ref))
    return tid

def read(mid):
    with db() as c: return c.execute('SELECT * FROM payments WHERE main_id=?',(mid,)).fetchone()

def refresh(row):
    t=api('GET','/transactions/'+row['tx_id'])
    if str(t.get('id'))!=row['tx_id']: raise HTTPException(502,'Resposta da operadora inconsistente.')
    save_tx(t,row['ref']); return read(row['main_id'])

def response(row):
    if not row: return {'state':'not_created'}
    state=row['state']; result={'state':state}
    if state not in ('paid','refused','refunded','canceled','cancelled','expired','chargeback','review') and row['code']:
        out=io.BytesIO(); qrcode.make(row['code']).save(out,format='PNG')
        result.update(code=row['code'],qrImage='data:image/png;base64,'+base64.b64encode(out.getvalue()).decode())
    return result

@app.middleware('http')
async def headers(request,call_next):
    r=await call_next(request); r.headers['Referrer-Policy']='no-referrer';r.headers['X-Content-Type-Options']='nosniff';r.headers['X-Frame-Options']='DENY';r.headers['Cache-Control']='no-store';return r

@app.get('/')
def page():
    path=ROOT/'public/index.html'
    if path.is_file(): return FileResponse(path)
    from fastapi.responses import RedirectResponse
    return RedirectResponse('/index.html')

@app.get('/api/health')
def health():
    # Teste real de autenticação, sem criar cobranças ou retornar dados da empresa.
    key=os.getenv('BEEHIVE_SECRET_KEY','')
    if not key: return {'ok':True,'beehiveConfigured':False,'beehiveHttpStatus':None}
    try:
        r=requests.get(BASE+'/company',auth=(key,'x'),headers={'Accept':'application/json'},timeout=(4,8),allow_redirects=False,stream=True)
        status=r.status_code
        r.close()
        print('beehive GET /company HTTP '+str(status),flush=True)
        return {'ok':True,'beehiveConfigured':True,'beehiveHttpStatus':status,'authenticated':status==200}
    except requests.RequestException as exc:
        print('beehive health '+type(exc).__name__,flush=True)
        return {'ok':True,'beehiveConfigured':True,'beehiveHttpStatus':None,'authenticated':False,'networkError':type(exc).__name__}

@app.get('/video.mp4')
def video_file():
    path=ROOT/'public/video.mp4'
    if not path.is_file(): raise HTTPException(404,'Vídeo ainda não enviado.')
    return FileResponse(path,media_type='video/mp4')

@app.post('/api/order-link')
async def order_link(request:Request):
    # Uso exclusivo servidor-a-servidor pelo checkout, após verificar a sessão do comprador.
    _,secret,public,_=config()
    supplied=request.headers.get('Authorization','')
    if not hmac.compare_digest(supplied,'Bearer '+secret):
        raise HTTPException(403,'Não autorizado.')
    try: body=await request.json()
    except ValueError: raise HTTPException(400,'Pedido inválido.')
    if not isinstance(body,dict): raise HTTPException(400,'Pedido inválido.')
    from starlette.concurrency import run_in_threadpool
    token=await run_in_threadpool(issue_token,body.get('transaction_id'))
    return {'url':public+'/#'+token}

@app.get('/api/session')
def session(request:Request):
    mid=authorize(request);get_main(mid);return {'confirmed':True}

@app.post('/api/pix')
def create(request:Request):
    mid=authorize(request); main=get_main(mid); _,_,public,shop=config()
    existing=read(mid)
    if existing: return response(refresh(existing) if existing['tx_id'] else existing)
    cust=main.get('customer') or {}; doc=cust.get('document') or {}
    if not all(isinstance(v,str) and v.strip() for v in (cust.get('name'),cust.get('email'),doc.get('number'))):
        raise HTTPException(422,'Dados do pedido incompletos. Contate o suporte.')
    customer={'name':cust['name'],'email':cust['email'],'document':{'number':doc['number'],'type':doc.get('type') or 'cpf'}}
    if cust.get('phone'): customer['phone']=cust['phone']
    # Use o endereço de rede do comprador registrado pelo checkout original.
    ip=main.get('ip')
    try:
        if not ipaddress.ip_address(ip).is_global: raise ValueError()
    except (ValueError,TypeError): raise HTTPException(422,'IP público do pedido indisponível. Contate o suporte.')
    ref='upsell-'+mid
    metadata=main.get('metadata') or {}
    if isinstance(metadata,str):
        try: metadata=json.loads(metadata)
        except ValueError: metadata={}
    if not isinstance(metadata,dict): metadata={}
    order_id=str(metadata.get('order_id') or main.get('externalRef') or mid)
    hook=signature('webhook')
    payload={'amount':AMOUNT,'paymentMethod':'pix','customer':customer,'items':[{'title':TITLE,'unitPrice':AMOUNT,'quantity':1,'tangible':True,'externalRef':'buque-rosas-bombons'}],'metadata':{'provider':'Upsell','user_email':cust['email'],'order_id':order_id,'checkout_url':public+'/','shop_url':shop},'ip':ip,'pix':{'expiresInSeconds':3600},'externalRef':ref,'postbackUrl':public+'/api/webhook/'+hook}
    # Reserva persistente antes do POST; se houver timeout, não repetir às cegas.
    with db() as c:
        cur=c.execute('INSERT OR IGNORE INTO payments(main_id,ref,state,updated) VALUES(?,?,?,?)',(mid,ref,'creating',time.time())); inserted=cur.rowcount==1
    if not inserted: return response(read(mid))
    try:
        t=api('POST','/transactions',payload); save_tx(t,ref)
    except HTTPException:
        with db() as c: c.execute("UPDATE payments SET state='review',updated=? WHERE main_id=? AND tx_id IS NULL",(time.time(),mid))
        raise
    return response(read(mid))

@app.get('/api/pix')
def status(request:Request):
    mid=authorize(request);row=read(mid)
    if row and row['tx_id'] and time.time()-row['updated']>5: row=refresh(row)
    return response(row)

@app.post('/api/webhook/{key}')
async def webhook(key:str,request:Request):
    if not hmac.compare_digest(key,signature('webhook')): raise HTTPException(403,'Não autorizado.')
    body=await request.json()
    if not isinstance(body,dict): raise HTTPException(400,'Payload inválido.')
    event=body.get('event')
    if not isinstance(event,str) or not event.startswith('transaction.'): return {'ok':True}
    data=body.get('data')
    if not isinstance(data,dict): raise HTTPException(400,'Payload inválido.')
    tid=valid_id(data.get('id'))
    # Nunca confiar no status fornecido no webhook; confirmar pela API.
    from starlette.concurrency import run_in_threadpool
    t=await run_in_threadpool(api,'GET','/transactions/'+tid); ref=t.get('externalRef')
    if not isinstance(ref,str) or not ref.startswith('upsell-'): return {'ok':True}
    with db() as c: row=c.execute('SELECT * FROM payments WHERE ref=?',(ref,)).fetchone()
    if row and (not row['tx_id'] or row['tx_id']==tid) and str(t.get('id'))==tid: save_tx(t,ref)
    return {'ok':True}


# Standalone checkout: explicit buyer consent, real buyer and delivery data.
# No synthetic identities; no automatic retries of POST /transactions.
def direct_customer(body):
    def field(key,limit=100):
        value=body.get(key)
        if not isinstance(value,str) or not value.strip() or len(value)>limit:
            raise HTTPException(422,'Preencha todos os dados da compra corretamente.')
        return value.strip()
    name=field('name'); email=field('email',254)
    cpf=re.sub(r'\D','',field('cpf',18))
    phone=re.sub(r'\D','',field('phone',25))
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email) or len(name.split())<2:
        raise HTTPException(422,'Informe nome completo e e-mail válidos.')
    if len(cpf)!=11 or len(set(cpf))==1:
        raise HTTPException(422,'Informe seu CPF válido.')
    for size in (9,10):
        check=(sum(int(cpf[i])*(size+1-i) for i in range(size))*10)%11
        if int(cpf[size])!=(0 if check==10 else check): raise HTTPException(422,'Informe seu CPF válido.')
    if len(phone) in (10,11): phone='55'+phone
    if len(phone) not in (12,13) or not phone.startswith('55'): raise HTTPException(422,'Informe um telefone brasileiro com DDD.')
    zip_code=re.sub(r'\D','',field('zipCode',12))
    state=field('state',2).upper()
    if len(zip_code)!=8 or state not in 'AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO'.split():
        raise HTTPException(422,'Informe CEP e UF válidos.')
    address={'street':field('street'),'streetNumber':field('streetNumber',20),'neighborhood':field('neighborhood'),'city':field('city'),'state':state,'zipCode':zip_code,'country':'BR'}
    complement=body.get('complement','')
    if isinstance(complement,str) and complement.strip(): address['complement']=complement.strip()[:100]
    return {'name':name,'email':email,'phone':'+'+phone,'document':{'number':cpf,'type':'cpf'},'address':address},address

def buyer_ip(request):
    raw=request.headers.get('x-vercel-forwarded-for') or request.headers.get('x-forwarded-for') if os.getenv('VERCEL') else None
    value=(raw.split(',')[0].strip() if raw else (request.client.host if request.client else ''))
    try:
        if not ipaddress.ip_address(value).is_global: raise ValueError()
    except ValueError: raise HTTPException(422,'Não foi possível identificar o IP público da conexão.')
    return value

def direct_result(t,ref):
    tid=verify(t,ref)
    state=str(t.get('status','unknown'))
    result={'state':state,'transactionId':tid}
    if state in ('paid','refused','refunded','canceled','cancelled','expired','chargeback'): return result
    code=code_from(t)
    if code:
        buf=io.BytesIO(); qrcode.make(code).save(buf,format='PNG')
        result.update(code=code,qrImage='data:image/png;base64,'+base64.b64encode(buf.getvalue()).decode())
    # A documentação também fornece secureUrl. Só aceite o host da própria operadora.
    url=t.get('secureUrl')
    if isinstance(url,str):
        parsed=urlparse(url)
        if parsed.scheme=='https' and parsed.hostname=='checkout.paybeehive.com' and not parsed.username and not parsed.password:
            result['secureUrl']=url
    return result

@app.post('/api/direct-pix')
def direct_create(request:Request,body:dict):
    _,_,public,shop=config()
    if body.get('consent') is not True: raise HTTPException(422,'Confirme que deseja gerar a cobrança de R$ 24,90.')
    if request.headers.get('origin')!=public: raise HTTPException(403,'Origem da solicitação inválida.')
    customer,address=direct_customer(body)
    ip=buyer_ip(request)
    ref='direct-'+secrets.token_hex(16)
    payload={'amount':AMOUNT,'paymentMethod':'pix','customer':customer,
             'items':[{'title':TITLE,'unitPrice':AMOUNT,'quantity':1,'tangible':True,'externalRef':'buque-rosas-bombons'}],
             'metadata':{'provider':'Upsell','user_email':customer['email'],'order_id':ref,'checkout_url':public+'/','shop_url':shop},
             'ip':ip,'pix':{'expiresInSeconds':3600},'shipping':{'address':address,'fee':0},'externalRef':ref}
    tx=api('POST','/transactions',payload)
    print('beehive transaction result fields='+','.join(sorted(k for k in ('id','amount','paymentMethod','status','externalRef','pix','qrCode','secureUrl') if k in tx))+' pixType='+type(tx.get('pix')).__name__,flush=True)
    result=direct_result(tx,ref)
    tid=result['transactionId']
    value=tid+'.'+ref+'.'+str(int(time.time())+86400)
    result['statusToken']=value+'.'+signature('direct:'+value)
    return result

@app.get('/api/direct-pix')
def direct_status(request:Request):
    token=request.headers.get('X-Pix-Token','')
    try:
        tid,ref,exp,sig=token.split('.')
        valid_id(tid)
        if not re.fullmatch(r'direct-[a-f0-9]{32}',ref) or int(exp)<time.time() or not hmac.compare_digest(sig,signature('direct:'+tid+'.'+ref+'.'+exp)): raise ValueError()
    except (ValueError,TypeError): raise HTTPException(403,'Link de pagamento inválido ou expirado.')
    tx=api('GET','/transactions/'+tid)
    if str(tx.get('id'))!=tid: raise HTTPException(502,'Resposta inconsistente da Beehive.')
    return direct_result(tx,ref)



# Diagnóstico separado do checkout. Dados deliberadamente inválidos.
# Valor fixo da oferta; teste restrito, com dados inválidos e sem exibir um Pix pagável.
from threading import Lock
_test_lock = Lock()
_test_last = 0.0

PIX_TEST_CUSTOMER = {
    'name': 'TESTE INVALIDO',
    'email': 'teste@example.invalid',
    'phone': '9529973100',
    'document': {'type': 'cpf', 'number': '98690828079'},
    'address': {'street': 'TESTE INVALIDO', 'streetNumber': '2',
                'neighborhood': 'TESTE', 'city': 'Boa Vista', 'state': 'RR',
                'zipCode': '69318750', 'country': 'BR'}
}

def test_error_text(value, key):
    # Não devolver credenciais ou resposta completa da operadora.
    if not isinstance(value, str):
        return None
    value = value.replace(key, '[oculto]')
    value = re.sub(r'(?:sk|pk)_(?:live|test)_[A-Za-z0-9_-]+', '[oculto]', value)
    value = re.sub(r'(?i)bearer\s+[A-Za-z0-9._-]+', '[oculto]', value)
    value = re.sub(r'(?i)basic\s+[A-Za-z0-9+/=]+', '[oculto]', value)
    value = re.sub(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', '[email]', value)
    return value[:350]

@app.post('/api/test-pix')
def test_pix(request: Request):
    global _test_last
    access = os.getenv('PIX_TEST_ACCESS', '')
    if not access or not hmac.compare_digest(request.headers.get('X-Test-Access',''),access):
        raise HTTPException(403,'Acesso ao diagnóstico não autorizado.')
    key,_,public,shop = config()
    if request.headers.get('origin') != public:
        raise HTTPException(403,'Origem inválida.')
    with _test_lock:
        now = time.monotonic()
        if _test_last and now-_test_last < 20:
            raise HTTPException(429,'Aguarde 20 segundos para testar novamente.')
        _test_last = now
    ref = 'diagnostic-'+secrets.token_hex(12)
    payload = {
        'amount': AMOUNT,
        'paymentMethod': 'pix',
        'customer': PIX_TEST_CUSTOMER,
        'items': [{'title':TITLE,'unitPrice':AMOUNT,'quantity':1,'tangible':True,'externalRef':'diagnostic'}],
        'metadata': {'provider':'Upsell diagnostic','user_email':'teste@example.invalid','order_id':ref,'checkout_url':public+'/','shop_url':shop},
        'ip':buyer_ip(request),
        'pix': {'expiresInSeconds': 3600},
        'shipping': {'fee':0,'address':PIX_TEST_CUSTOMER['address']},
        'externalRef':ref
    }
    try:
        with requests.post(BASE+'/transactions',json=payload,auth=(key,'x'),
                           headers={'Accept':'application/json'},
                           timeout=(5,20),allow_redirects=False) as response:
            status=response.status_code
            print('beehive diagnostic HTTP '+str(status),flush=True)
            result={'beehiveHttpStatus':status,'rejected':not response.ok}
            if response.ok:
                result['message']='A operadora aceitou uma solicitação inválida. Verifique o painel; nenhum código de pagamento será exibido.'
                return result
            try:
                data=response.json()
            except ValueError:
                data={}
            messages=[]
            def collect(value,depth=0):
                if depth>3 or len(messages)>=8:
                    return
                if isinstance(value,str):
                    msg=test_error_text(value,key)
                    if msg: messages.append(msg)
                elif isinstance(value,list):
                    for item in value[:8]: collect(item,depth+1)
                elif isinstance(value,dict):
                    for field,val in list(value.items())[:12]:
                        if re.fullmatch(r'[A-Za-z0-9_.\[\]-]{1,60}',str(field)):
                            collect(val,depth+1)
            if isinstance(data,dict):
                for field in ('message','error','errors','detail','issues'):
                    collect(data.get(field))
            result['messages']=messages
            return result
    except requests.RequestException as exc:
        print('beehive diagnostic network error '+type(exc).__name__,flush=True)
        return {'beehiveHttpStatus':None,'networkError':type(exc).__name__,'message':'Sem resposta HTTP da Beehive.'}


if (ROOT/'public').is_dir():
    app.mount('/media',StaticFiles(directory=ROOT/'public'),name='media')

if __name__=='__main__':
    import sys
    if len(sys.argv)==3 and sys.argv[1]=='link':
        print(config()[2]+'/#'+issue_token(sys.argv[2]))
    elif len(sys.argv)==2 and sys.argv[1]=='list':
        with db() as c:
            for r in c.execute('SELECT main_id,ref,tx_id,state,updated FROM payments'): print(dict(r))
    elif len(sys.argv)==4 and sys.argv[1]=='recover':
        mid=valid_id(sys.argv[2]); tid=valid_id(sys.argv[3]); row=read(mid)
        if not row or (row['tx_id'] and row['tx_id']!=tid): raise SystemExit('Registro incompatível.')
        t=api('GET','/transactions/'+tid)
        if str(t.get('id'))!=tid: raise SystemExit('ID incompatível.')
        save_tx(t,row['ref']); print('Registro recuperado.')
    else: print('Comandos: link ID_PRINCIPAL | list | recover ID_PRINCIPAL ID_UPSELL')
