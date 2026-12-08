import os, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
from fastapi.testclient import TestClient
import app as a

class Flow(unittest.TestCase):
    def test_flow(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{'BEEHIVE_SECRET_KEY':'mock-only','UPSELL_SIGNING_SECRET':'x'*40,'PUBLIC_URL':'https://upsell.example.com','SHOP_URL':'https://shop.example.com'}), patch.object(a,'DB',str(Path(temp)/'test.sqlite3')):
            main={'id':1,'status':'paid','externalRef':'order-1','customer':{'name':'Comprador de Teste','email':'buyer@example.com','document':{'number':'00000000000','type':'cpf'}},'ip':'8.8.8.8'}
            tx={'id':2,'amount':2490,'paymentMethod':'pix','status':'waiting_payment','externalRef':'upsell-1','pix':'000201MOCK_NOT_PAYABLE'}
            calls=[]
            def fake(method,path,payload=None):
                if method=='POST':
                    calls.append(payload);return dict(tx)
                return dict(main if path.endswith('/1') else tx)
            with patch.dict(os.environ,{'DATABASE_URL':'','POSTGRES_URL':'','VERCEL':''}), patch.object(a,'api',side_effect=fake):
                c=TestClient(a.app)
                self.assertEqual(c.post('/api/pix').status_code,403)
                self.assertEqual(c.post('/api/order-link',json={'transaction_id':1}).status_code,403)
                link=c.post('/api/order-link',headers={'Authorization':'Bearer '+'x'*40},json={'transaction_id':1})
                self.assertEqual(link.status_code,200)
                h={'X-Upsell-Token':link.json()['url'].split('#',1)[1]}
                self.assertEqual(c.get('/api/session',headers=h).status_code,200)
                self.assertEqual(c.get('/api/pix',headers=h).json()['state'],'not_created')
                result=c.post('/api/pix',headers=h).json()
                self.assertTrue(result['qrImage'].startswith('data:image/png;base64,'))
                self.assertEqual(result['code'],tx['pix'])
                c.post('/api/pix',headers=h)
                self.assertEqual(len(calls),1)
                self.assertEqual(calls[0]['amount'],2490)
                self.assertEqual(calls[0]['customer']['email'],main['customer']['email'])
                tx['status']='paid'
                w=c.post('/api/webhook/'+a.signature('webhook'),json={'event':'transaction.paid','data':{'id':2}})
                self.assertEqual(w.status_code,200)
                self.assertEqual(c.get('/api/pix',headers=h).json(),{'state':'paid'})
                self.assertEqual(c.post('/api/webhook/wrong',json={}).status_code,403)
if __name__=='__main__':unittest.main()
