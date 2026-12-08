# Upsell — Beehive Pix

Página responsiva e backend Python/FastAPI. O valor é fixado no servidor em 2490 centavos. Sem dados pessoais fixos e sem chave secreta no navegador.

## Instalação

1. Instale Python 3.11+ e execute `python -m venv .venv`. Ative o ambiente virtual e rode `pip install -r requirements.txt`.
2. Configure as variáveis de ambiente do servidor conforme `.env.example`. Obtenha a chave em Configurações > Credenciais de API no painel Beehive. Gere `UPSELL_SIGNING_SECRET` com `python -c "import secrets; print(secrets.token_hex(32))"`. Não publique nem envie a chave ao navegador. `PUBLIC_URL` e `SHOP_URL` devem apontar para seus domínios HTTPS. Se usar arquivo `.env`, carregue-o no ambiente de cada processo; o código não lê o arquivo automaticamente.
3. Coloque o vídeo original em `public/video.mp4`. Para mudar a URL do vídeo ou o destino da recusa, edite `CONFIG` em `public/index.html`.
4. Execute `uvicorn app:app --host 127.0.0.1 --port 8000` e publique atrás de um proxy HTTPS. Use armazenamento SQLite persistente, protegido e fora do diretório público; defina `UPSELL_DB` se necessário. Não exponha o comando administrativo na internet.
5. Após a confirmação de um pedido principal na Beehive, gere o link individual com `python app.py link ID_DA_TRANSACAO_PRINCIPAL` (ambiente já configurado). O checkout deve executar o equivalente de `issue_token` apenas no servidor, após verificar que o pedido pertence à sessão do comprador. Redirecione o comprador para a URL resultante. O token é válido por 24 horas. Se o checkout principal for outro gateway, adapte essa validação com a API dele antes de publicar.
6. O botão gera a cobrança sob demanda. A página consulta o status periodicamente; o backend também aceita o webhook documentado e confirma a transação pela API. O comando `python app.py list` lista as cobranças vinculadas. O envio físico conjunto exige integração do seu sistema de pedidos/expedição com os registros pagos (não é feito automaticamente neste pacote).

## Referência e testes

- https://docs.beehivehub.io/api-reference/introduction
- https://docs.beehivehub.io/api-reference/transactions/create-transaction
- https://docs.beehivehub.io/api-reference/transactions/get-transaction
- https://docs.beehivehub.io/api-reference/webhooks/webhook-event

Para executar o teste local: `pip install httpx` e `python -m unittest -v test_app`.
O teste simula as respostas da operadora, incluindo o Pix, o bloqueio de cobrança duplicada e a confirmação via webhook. Nenhum pagamento real é gerado. O código Pix de teste é deliberadamente inválido para pagamento. A documentação pública tipa o campo `pix` como string ou null sem exemplo de Pix não nulo; o código suporta a string EMV e alguns formatos comuns de objeto, mas é necessário validar o retorno real com a operadora.

Caso a criação retorne erro ambíguo/timeout, a cobrança fica em revisão e não é recriada automaticamente. Confira no painel e, se houver cobrança vinculada, use `python app.py recover ID_PRINCIPAL ID_UPSELL` para reconciliar. Não apague registros sem confirmar a situação na operadora. O texto de sorteio está desativado por padrão; só use se a seleção for verdadeira e verificável.
