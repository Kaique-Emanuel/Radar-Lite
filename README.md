# Radar Lite

Monitor de licitações públicas que roda no próprio computador. Ele consulta a API do
[PNCP](https://pncp.gov.br) (Portal Nacional de Contratações Públicas), guarda o que
encontra num banco SQLite local e avisa no **Telegram** quando surge uma contratação
com as palavras que você cadastrou.

Pensado para quem acompanha pregões e não quer ficar abrindo portais várias vezes ao dia.

**[⬇ Windows](https://github.com/Kaique-Emanuel/Radar-Lite/releases/latest/download/Radar-Windows.zip)** · **[⬇ Linux](https://github.com/Kaique-Emanuel/Radar-Lite/releases/latest/download/Radar-Linux.tar.gz)**

![Tela principal](docs/img/principal-escuro.png)

## O que faz

- **Coleta** as contratações com propostas abertas e, a cada verificação, as novas publicações.
- **Interesses:** você cadastra termos (ex.: `mouse`, `escavadeira`), com estado e valor
  mínimo opcionais. Quando uma licitação nova casa com um termo, o aviso chega no Telegram.
  Também dá para pedir o aviso das que já estavam abertas (até 15 por verificação).
- **Meus pregões:** o botão "Vou participar" registra a sessão e o Radar avisa no Telegram
  antes dela (dois lembretes configuráveis, por exemplo 1 dia e 30 minutos antes).
- **Busca configurável:** estado, várias modalidades e intervalo de verificação, tudo pela interface.
- **Atualizar agora:** botão que roda a verificação na hora.
- **Dados onde você quiser:** a pasta do banco é escolhida na interface, inclusive num
  pendrive, com opção de mover os dados existentes.
- **Aviso de versão nova:** o Radar consulta o GitHub e mostra o link para baixar.
- **Tema claro e escuro.**
- **Limpeza automática:** licitações encerradas são apagadas, exceto as que já geraram aviso
  ou que estão em "Meus pregões".

| Meus interesses | Meus pregões |
| --- | --- |
| ![Meus interesses](docs/img/interesses.png) | ![Meus pregões](docs/img/pregoes.png) |

| Configurações | Tema claro |
| --- | --- |
| ![Configurações](docs/img/configuracoes.png) | ![Tema claro](docs/img/principal-claro.png) |

## Como funciona

```
agendador (APScheduler)
   └─ ciclo a cada N horas
        1. envia avisos pendentes no Telegram
        2. coleta novas publicações do PNCP e grava no SQLite
        3. remove licitações encerradas
        4. casa as novas com os interesses e avisa
```

Na primeira execução, um cadastro orienta a escolha de modalidades, estado e frequência.
Sem uma busca definida, o Radar não executa verificações. A primeira busca pode levar de
20 a 40 minutos por modalidade; escolher "Todos" os estados ou três ou mais modalidades
pode levar muitas horas. Mantenha o computador ligado e o Radar aberto. É possível cadastrar
um primeiro interesse nessa etapa e conectar o Telegram depois em Configurações.

Na primeira busca, o Radar carrega as contratações com propostas abertas (janela de 180 dias)
**sem gerar avisos**, para não inundar o Telegram. A API do PNCP não filtra essa carga por
palavra-chave: os interesses filtram a lista de oportunidades e os avisos, não os registros
gravados. Depois da carga inicial, só o que for publicado a partir dali dispara alerta.

Para reduzir o tempo dos ciclos, o Radar guarda, por modalidade e estado, a publicação mais
recente vista no dia atual — inclusive as que não têm prazo de encerramento e não entram no
banco. Nos ciclos seguintes, consulta as páginas do dia da mais recente para a mais antiga e
para quando encontra a fronteira já vista, com uma página de sobreposição para tolerar empates.
Como o PNCP não documenta garantia de ordenação, o programa verifica os extremos e cada
fronteira percorrida; se a ordem divergir, o total de páginas mudar ou o cursor parecer
inconsistente, faz uma varredura completa. Dias anteriores continuam sendo varridos por inteiro;
se o prazo de oito minutos interromper um deles, a próxima execução retoma da última página
concluída. O modo completo pode ser forçado com a configuração `coleta_modo=completa`.

Durante cargas e verificações, a tela inicial e as Configurações mostram o progresso,
os itens recebidos e gravados e uma estimativa de tempo restante. A estimativa aparece
depois das primeiras páginas e o percentual pode ser aproximado enquanto faltam totais.
Se a conexão falhar, a carga salva cada página concluída, retoma com uma página de sobreposição
e tenta novamente antes de agendar novas tentativas automáticas com espera crescente. Se o PNCP
ficar sem responder, o Radar informa a espera, mas continua tentando; não é necessário reiniciá-lo.
O ciclo de verificação não roda em paralelo com a carga inicial, pois ambos atualizam as mesmas
licitações no SQLite. Enquanto a carga estiver ativa, acompanhe a barra.

Modalidades disponíveis: Pregão - Eletrônico, Dispensa, Concorrência - Eletrônica,
Credenciamento e Inexigibilidade. Marcar mais modalidades deixa a primeira busca mais demorada.
As oportunidades e os avisos respeitam as modalidades e o estado selecionados. Ao desmarcar
modalidades ou restringir o estado, o Radar mostra uma prévia e pede confirmação antes de
apagar as licitações que saíram da busca; as de **Meus pregões** são preservadas.

## Stack

Python 3.12 · FastAPI · Uvicorn · SQLAlchemy (SQLite) · APScheduler · httpx · Jinja2 ·
HTML, CSS e JavaScript puros (sem framework) · PyInstaller (empacotamento para Windows e Linux)

## Instalação

Não precisa instalar Python.

**Windows:** baixe o `Radar-Windows.zip`, extraia **todo** o conteúdo numa pasta e abra o
`Radar.exe`. Como o programa não tem assinatura digital, o SmartScreen pode mostrar um aviso.

**Linux:** baixe o `Radar-Linux.tar.gz` e, no terminal, na pasta do download:

```bash
mkdir radar
tar -xzf Radar-Linux.tar.gz -C radar
./radar/Radar
```

O navegador abre em `http://localhost:8765`. Para fechar, use **Encerrar o Radar** nas
Configurações (no Windows, também pelo ícone na bandeja).

Guarde o programa numa pasta em que você possa gravar: os dados ficam junto dele, a não ser
que você escolha outra pasta nas Configurações.

## Executando a partir do código-fonte

Requisitos: Python 3.12 e Git.

**Linux / macOS**

```bash
git clone https://github.com/Kaique-Emanuel/Radar-Lite.git
cd Radar-Lite
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python radar.py
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/Kaique-Emanuel/Radar-Lite.git
cd Radar-Lite
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python radar.py
```

O programa abre o navegador em `http://localhost:8765`.

## Configurando o Telegram

1. No Telegram, converse com o [@BotFather](https://t.me/BotFather), envie `/newbot` e
   copie o token do seu bot.
2. No Radar, abra **Configurações → Telegram** e cole o token.
3. Abra o link (ou leia o QR code) mostrado na tela, toque em **Iniciar** no Telegram e
   clique em **Já toquei em Iniciar**.
4. Use **Enviar mensagem de teste** para confirmar.
5. Em **Configurações → Busca**, escolha estado e uma ou mais modalidades e salve. Em **Meus interesses**,
   cadastre os termos.

Ao atualizar uma instalação antiga, o Radar cria uma cópia `radar.db.bak-0` antes da primeira
migração do banco. As modalidades selecionadas ficam salvas na configuração; acrescentar uma
modalidade carrega apenas os dados que ainda não foram carregados para o estado atual.

## Estrutura

```
radar.py                ponto de entrada (servidor local, bandeja no Windows)
radar.spec              configuração do PyInstaller
app/
  main.py               aplicação FastAPI e agendador
  config.py             caminhos e localização do banco
  core/                 PNCP, coleta, casamento de interesses, Telegram, lembretes
  storage/              modelos SQLAlchemy e acesso ao banco
  web/                  rotas, templates Jinja2 e arquivos estáticos
```

## Segurança e privacidade

- O servidor atende só em `localhost`: requisições com `Host` diferente são recusadas, e
  requisições que alteram dados exigem `Origin`/`Referer` da própria aplicação (proteção
  contra CSRF).
- Nada é enviado a terceiros além das consultas à API pública do PNCP, da verificação de
  versão no GitHub e das mensagens ao seu bot no Telegram.
- **Atenção:** o token do bot fica guardado em texto puro no arquivo do banco SQLite.
  Trate esse arquivo como sensível e, se ele vazar, revogue o token com `/revoke` no BotFather.

## Limitações conhecidas

- Roda localmente: só verifica licitações enquanto o computador está ligado e o programa aberto.
- A atualização automática ainda não está disponível.
- Há versões prontas para Windows e Linux; não há versão para macOS.
- No Linux não há ícone na bandeja.

## Em desenvolvimento

- [x] Cadastro inicial no primeiro uso, com edição posterior e interesse opcional
- [x] Prévia e confirmação ao apagar licitações fora das modalidades/estado selecionados,
  preservando "Meus pregões"
- [x] Barra de progresso na busca, com quantidade coletada e tempo estimado
- [x] Retomada por página e novas tentativas automáticas para a carga inicial
- [x] Releases no GitHub para Windows e Linux
- [ ] Atualização automática do programa
- [x] Versão exibida na interface e endpoint de saúde
- [x] Migrações versionadas e backup do banco antes de atualizar o schema
- [x] Seleção de múltiplas modalidades e carga incremental sem repetir modalidades já carregadas
- [x] Ampliação para as cinco modalidades confirmadas na API do PNCP
- [x] Ignorar coletas sem data de encerramento e remover uma vez os registros antigos sem participações/avisos
- [x] Coleta incremental do dia atual com fallback completo e retomada de dias encerrados
- [x] Aviso de nova versão disponível
- [x] Testes automatizados (pytest)

## Licença

Copyright © 2026 Kaique Emanuel Silva. Todos os direitos reservados. Veja o arquivo `LICENSE`.
