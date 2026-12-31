# StreamHub

Um painel único para acompanhar e controlar lives na **Twitch**, na **Kick** e no **TikTok** ao mesmo tempo. Ele junta chat, atividades e números das plataformas em uma tela só, que pode ficar no segundo monitor ou dentro do OBS como dock.

O StreamHub roda no seu próprio computador. Ele não transmite vídeo: a transmissão continua sendo feita pelo OBS.

## O que ele mostra

| Recurso | Twitch | Kick | TikTok |
|---|:---:|:---:|:---:|
| Ler o chat | ✅ | ✅ | ✅ |
| Enviar mensagem no chat | ✅ | ✅ | ❌ |
| Espectadores e tempo de live | ✅ | ✅ | ✅ |
| Alterar título e jogo/categoria | ✅ | ✅ | ❌ |
| Feed de atividades | ✅ | ✅ | ✅ |
| Follows recebidos com o StreamHub fechado | ✅ | ❌ | ❌ |

### Twitch

- Chat com emotes e cargos (mod, sub, VIP)
- Follows, subs, resubs, subs presenteados, bits e raids
- Follows recebidos com o StreamHub fechado aparecem na próxima abertura, com a etiqueta **offline**

### Kick

- Chat com emotes e cargos
- Follows, subs, subs presenteados e KICKs
- Os eventos chegam por webhook, por isso a Kick precisa de um túnel (veja o [passo 5](#5-ligar-o-chat-e-os-eventos-da-kick))

### TikTok (somente leitura)

- Chat, presentes, follows, compartilhamentos e assinantes
- Espectadores, tempo de live e curtidas

Pelo StreamHub **não é possível** enviar mensagens no chat do TikTok nem mudar o título ou o jogo da live. A leitura usa a biblioteca não oficial [TikTokLive](https://github.com/isaackogan/TikTokLive), que pode parar de funcionar quando o TikTok muda algo.

### Título e jogo

Na Twitch e na Kick, você pode usar o mesmo título e jogo nas duas, definir um para cada ou atualizar só uma delas. O jogo é procurado nas duas plataformas e, se o nome não bater, dá para escolher manualmente.

### Chat e atividades

Cada mensagem tem a etiqueta da plataforma de origem. Você pode responder na Twitch e na Kick juntas ou só em uma, e esconder uma plataforma do chat e do feed.

## Requisitos

- Windows com PowerShell
- [Python 3.11 ou superior](https://www.python.org/downloads/)
- [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/), necessário para o chat e os eventos da Kick
- Verificação em duas etapas ativa na Twitch e na Kick, caso elas peçam para liberar a área de desenvolvedor

Para instalar o Python e o cloudflared pelo PowerShell:

```powershell
winget install Python.Python.3.13
winget install Cloudflare.cloudflared
```

Depois, feche e abra o PowerShell.

## Instalação

### 1. Baixar o projeto

```powershell
git clone https://github.com/pedro-abritta/streamhub.git
cd streamhub
```

Sem o Git, clique em **Code → Download ZIP** no GitHub, extraia o arquivo e abra o PowerShell na pasta. Nesse caso, desbloqueie os arquivos antes de continuar:

```powershell
Get-ChildItem -Recurse | Unblock-File
```

### 2. Criar as chaves de acesso

Cada pessoa usa as próprias chaves, criadas de graça nos sites das plataformas.

**Twitch**

1. Acesse [dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps) e clique em **Register Your Application**.
2. Preencha:
   - **Name:** qualquer nome único
   - **OAuth Redirect URLs:** `http://localhost:8787/auth/twitch/callback`
   - **Category:** Broadcaster Suite
   - **Client Type:** Confidential
3. Crie o app e clique em **Manage**.
4. Copie o **Client ID**, clique em **New Secret** e copie o **Client Secret**.

**Kick**

1. Acesse [kick.com/settings/developer](https://kick.com/settings/developer) e crie um app.
2. Em **Redirect URL**, use `http://localhost:8787/auth/kick/callback`.
3. Marque as permissões para ler usuário, ler canal, atualizar canal, escrever no chat e inscrever em eventos.
4. Copie o **Client ID** e o **Client Secret**.

**TikTok**

Não precisa de chave nem de login, só do nome de usuário do canal.

> As Redirect URLs precisam ser exatamente iguais às de cima, sem barra no final.

### 3. Preencher o arquivo `.env`

Na pasta do projeto, rode:

```powershell
.\start.ps1
```

Na primeira vez, o script cria o arquivo `.env` a partir do `.env.example` e abre no Bloco de Notas. Preencha sem aspas e sem espaços, e salve:

```env
TWITCH_CLIENT_ID=
TWITCH_CLIENT_SECRET=
KICK_CLIENT_ID=
KICK_CLIENT_SECRET=
TIKTOK_USERNAME=
```

| Variável | Para que serve |
|---|---|
| `TWITCH_CLIENT_ID` | Client ID do app da Twitch |
| `TWITCH_CLIENT_SECRET` | Client Secret do app da Twitch |
| `KICK_CLIENT_ID` | Client ID do app da Kick |
| `KICK_CLIENT_SECRET` | Client Secret do app da Kick |
| `TIKTOK_USERNAME` | Usuário do TikTok, sem a arroba |
| `TIKTOK_SIGN_API_KEY` | Opcional. Chave do [Euler Stream](https://www.eulerstream.com), para o caso de o TikTok dar erro de limite (429) |
| `PORT` | Porta do painel. Padrão: `8787`. Se mudar, altere também as Redirect URLs |
| `TUNNEL_MODE` | `quick` (padrão), `named` (túnel fixo) ou `off` (sem túnel) |
| `TUNNEL_NAME` | Nome do túnel. Só para o modo `named` |
| `PUBLIC_URL` | Endereço público do túnel. Só para o modo `named` |
| `CLOUDFLARED_PATH` | Opcional. Caminho do cloudflared, se não estiver no local padrão |
| `FOLLOW_BACKFILL_DAYS` | Quantos dias de follows antigos da Twitch buscar na primeira execução. Padrão: `7`. Use `0` para não buscar |

### 4. Iniciar e conectar as contas

1. Rode `.\start.ps1` de novo.
2. Abra [http://localhost:8787](http://localhost:8787) no navegador.
3. Clique em **Conectar Twitch** e **Conectar Kick**. O login fica salvo, então só é preciso fazer isso uma vez.

O TikTok conecta sozinho quando a live começa. Enquanto ela está offline, o StreamHub tenta de novo a cada 45 segundos.

### 5. Ligar o chat e os eventos da Kick

A Kick envia o chat e os eventos para um endereço na internet. O StreamHub cria esse endereço usando um túnel gratuito da Cloudflare.

1. Com o StreamHub aberto, copie a URL terminada em `/webhooks/kick` que aparece no painel.
2. Em [kick.com/settings/developer](https://kick.com/settings/developer), abra o seu app e ligue **Enable webhooks**.
3. Cole a URL e salve.
4. Mande uma mensagem no chat da Kick para testar. O status deve mudar para "Kick: recebendo eventos".

> No modo `quick`, a URL **muda toda vez que o StreamHub reinicia**, e você precisa colar a nova no app da Kick.

#### Opcional: endereço fixo

Com um domínio na Cloudflare, você configura a URL na Kick uma vez só:

```powershell
cloudflared tunnel login
cloudflared tunnel create streamhub
cloudflared tunnel route dns streamhub hub.seudominio.com.br
```

No `.env`:

```env
TUNNEL_MODE=named
TUNNEL_NAME=streamhub
PUBLIC_URL=https://hub.seudominio.com.br
```

Depois, cole `https://hub.seudominio.com.br/webhooks/kick` no app da Kick.

## O que o `start.ps1` faz

1. Cria o `.env`, se ele ainda não existir, e abre para você preencher.
2. Cria um ambiente Python isolado na pasta `.venv`.
3. Instala as dependências do `requirements.txt`.
4. Inicia o StreamHub em `http://localhost:8787`, junto com o túnel da Kick.

No dia a dia, basta rodar `.\start.ps1`. Deixe a janela do PowerShell aberta durante a live. Para encerrar, pressione `Ctrl + C`.

## Usar dentro do OBS

No OBS, abra **Docks → Custom Browser Docks** (o nome pode aparecer traduzido), adicione as URLs que quiser e clique em **Apply**:

| Dock | URL |
|---|---|
| Painel completo | `http://localhost:8787` |
| Chat | `http://localhost:8787/?view=chat` |
| Atividades | `http://localhost:8787/?view=atividades` |
| Título e jogo | `http://localhost:8787/?view=info` |
| Números da live | `http://localhost:8787/?view=numeros` |

## Segurança

Nunca publique nem mostre em live estes arquivos:

- **`.env`**: contém as chaves dos seus apps
- **`tokens.json`**: criado quando você conecta as contas, contém os acessos aos seus canais

Os dois já estão no `.gitignore`, assim como o `state.json`, que guarda até quando o StreamHub esteve aberto para buscar os follows perdidos.

Se algum deles vazar, gere novos Client Secrets na Twitch e na Kick e reconecte as contas.

Pelo túnel, só a rota de webhook da Kick fica acessível. O painel continua disponível apenas no seu computador, e a assinatura de cada evento da Kick é verificada.

## Problemas comuns

| Problema | Solução |
|---|---|
| O Windows bloqueia o `start.ps1` | Rode `powershell -ExecutionPolicy Bypass -File .\start.ps1` |
| Erro de "redirect mismatch" no login | Confira se a Redirect URL do app é idêntica à do passo 2 |
| O chat da Kick não aparece | Copie a URL atual do painel, cole de novo no app da Kick e confira se **Enable webhooks** está ligado |
| "cloudflared não encontrado" | Rode `winget install Cloudflare.cloudflared` e reinicie o StreamHub |
| A Kick recusa a atualização (403) | Marque a permissão de atualizar canal no app da Kick e conecte a conta de novo |
| "a Kick recusou: kicks.gifted" | A Kick não aceitou esse evento no seu app. O resto funciona normalmente |
| "Twitch: conectado · sem: subs, bits" | Normal em canais que ainda não são afiliados |
| Os números não aparecem | A live precisa estar no ar |
| O TikTok aparece como offline com a live no ar | Confira o `TIKTOK_USERNAME` e espere 1 minuto |
| O TikTok dá erro 429 | Preencha o `TIKTOK_SIGN_API_KEY` |
| O TikTok parou de conectar | Atualize a biblioteca: `.\.venv\Scripts\python.exe -m pip install -U TikTokLive` |
| Um follow da Twitch não aparece na hora | A Twitch às vezes registra o follow sem enviar o aviso |
| O StreamHub não abre depois de mover a pasta ou trocar de PC | Apague a pasta `.venv` e rode o `start.ps1` de novo |

## Estrutura do projeto

Feito com Python, FastAPI, HTML, CSS e JavaScript puro.

```
app/
  main.py              rotas: login, API, WebSocket do painel e webhook da Kick
  events.py            converte chat e alertas para um formato único
  bus.py               distribui os eventos para as abas abertas do painel
  twitch_events.py     chat e alertas da Twitch (EventSub WebSocket)
  missed_follows.py    busca follows da Twitch recebidos com o StreamHub fechado
  tunnel.py            inicia o cloudflared e descobre a URL pública
  tiktok_live.py       leitura da live do TikTok (TikTokLive)
  platforms/base.py    OAuth, renovação de token e formato comum
  platforms/twitch.py  API da Twitch
  platforms/kick.py    API da Kick
  static/              painel (HTML, CSS e JavaScript)
```
