(() => {
  const botaoPastas = document.getElementById('botaoPastas');
  const painel = document.getElementById('painelPastas');
  if (!botaoPastas || !painel) {
    return;
  }

  const atalhosPastas = document.getElementById('atalhosPastas');
  const conteudoNavegacao = document.getElementById('conteudoNavegacao');
  const caminhoAtual = document.getElementById('caminhoAtual');
  const listaPastas = document.getElementById('listaPastas');
  const erroPastas = document.getElementById('erroPastas');
  const escolherPasta = document.getElementById('escolherPasta');
  const criarPasta = document.getElementById('criarPasta');
  const semPermissaoPasta = document.getElementById('semPermissaoPasta');
  const modalNovaPasta = document.getElementById('modalNovaPasta');
  const caminhoNovaPasta = document.getElementById('caminhoNovaPasta');
  const formNovaPasta = document.getElementById('formNovaPasta');
  const nomeNovaPasta = document.getElementById('nomeNovaPasta');
  const erroNovaPasta = document.getElementById('erroNovaPasta');
  const cancelarNovaPasta = document.getElementById('cancelarNovaPasta');
  const confirmarNovaPasta = document.getElementById('confirmarNovaPasta');
  let atalhosCarregados = false;
  let pastaAtual = null;
  let pastaPai = null;
  let pastaGravavel = false;

  function atualizarAcoesPasta(gravavel) {
    pastaGravavel = Boolean(gravavel);
    escolherPasta.disabled = !pastaAtual || !pastaGravavel;
    criarPasta.disabled = !pastaAtual || !pastaGravavel;
    criarPasta.title = !pastaGravavel
      ? 'Esta pasta é somente leitura.'
      : '';
    semPermissaoPasta.hidden = pastaGravavel;
  }

  function mostrarErro(texto) {
    erroPastas.textContent = texto;
    erroPastas.hidden = false;
  }

  function limparErro() {
    erroPastas.textContent = '';
    erroPastas.hidden = true;
  }

  function criarConteudoItem(iconeTexto, nomeTexto, { grande = false } = {}) {
    const icone = document.createElement('span');
    icone.textContent = iconeTexto || '📁';
    if (grande) {
      icone.classList.add('item-pasta__icone--grande');
    }

    const texto = document.createElement('span');
    texto.textContent = nomeTexto;

    return [icone, texto];
  }

  async function carregarPasta(caminho) {
    limparErro();
    try {
      const resposta = await fetch(`/config/pastas/listar?caminho=${encodeURIComponent(caminho)}`);
      const dados = await resposta.json();
      if (!resposta.ok) {
        mostrarErro(dados.erro || 'Não foi possível abrir esta pasta.');
        return;
      }

      pastaAtual = dados.caminho;
      pastaPai = dados.pai;
      atualizarAcoesPasta(dados.gravavel);
      caminhoAtual.textContent = dados.caminho;
      listaPastas.replaceChildren();
      for (const nome of dados.pastas) {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'item-pasta';
        item.dataset.acaoPasta = 'abrir';
        item.dataset.nome = nome;
        item.replaceChildren(...criarConteudoItem('📁', nome, { grande: true }));
        listaPastas.appendChild(item);
      }
      conteudoNavegacao.hidden = false;
    } catch (erro) {
      mostrarErro('Não foi possível abrir esta pasta.');
    }
  }

  async function carregarAtalhos() {
    limparErro();
    try {
      const resposta = await fetch('/config/pastas/atalhos');
      const dados = await resposta.json();
      if (!resposta.ok) {
        mostrarErro(dados.erro || 'Não foi possível carregar as pastas.');
        return;
      }

      atalhosPastas.replaceChildren();
      for (const atalho of dados.atalhos) {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'item-pasta';
        item.dataset.acaoPasta = 'atalho';
        item.dataset.caminho = atalho.caminho;
        item.replaceChildren(...criarConteudoItem(atalho.icone, atalho.nome, { grande: false }));
        atalhosPastas.appendChild(item);
      }
      atalhosCarregados = true;
      if (dados.atalhos.length) {
        await carregarPasta(dados.atalhos[0].caminho);
      } else {
        conteudoNavegacao.hidden = true;
        mostrarErro('Nenhuma pasta disponível para navegar.');
      }
    } catch (erro) {
      mostrarErro('Não foi possível carregar as pastas.');
    }
  }

  function caminhoFilho(nome) {
    return `${pastaAtual.replace(/[\\/]+$/, '')}/${nome}`;
  }

  document.addEventListener('click', async (event) => {
    if (!(event.target instanceof Element)) {
      return;
    }
    const procurar = event.target.closest('[data-acao="procurar-pasta"]');
    if (procurar) {
      painel.hidden = !painel.hidden;
      if (!painel.hidden && !atalhosCarregados) {
        await carregarAtalhos();
      }
      return;
    }

    if (!painel.contains(event.target)) {
      return;
    }
    const botao = event.target.closest('button');
    if (!botao || !painel.contains(botao)) {
      return;
    }

    if (botao.dataset.acaoPasta === 'atalho') {
      await carregarPasta(botao.dataset.caminho);
    } else if (botao.dataset.acaoPasta === 'abrir') {
      await carregarPasta(caminhoFilho(botao.dataset.nome));
    } else if (botao.id === 'subirPasta') {
      if (pastaPai) {
        await carregarPasta(pastaPai);
      } else {
        pastaAtual = null;
        pastaGravavel = false;
        atualizarAcoesPasta(false);
        conteudoNavegacao.hidden = true;
        limparErro();
      }
    } else if (botao.id === 'escolherPasta') {
      if (pastaAtual) {
        document.getElementById('campoPasta').value = pastaAtual;
        painel.hidden = true;
      }
    } else if (botao.id === 'criarPasta') {
      if (!pastaAtual || !pastaGravavel || !modalNovaPasta) {
        return;
      }
      caminhoNovaPasta.textContent = pastaAtual;
      nomeNovaPasta.value = '';
      erroNovaPasta.textContent = '';
      erroNovaPasta.hidden = true;
      modalNovaPasta.showModal();
      nomeNovaPasta.focus();
    }
  });

  modalNovaPasta?.addEventListener('close', () => criarPasta.focus());
  modalNovaPasta?.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      modalNovaPasta.close();
    }
  });
  cancelarNovaPasta?.addEventListener('click', () => modalNovaPasta.close());

  formNovaPasta?.addEventListener('submit', async (event) => {
    event.preventDefault();
    const nome = nomeNovaPasta.value.trim();
    let erro = '';
    if (!nome) {
      erro = 'Digite um nome para a pasta.';
    } else if (/[\\/:"*?<>|]/.test(nome)) {
      erro = 'O nome não pode conter / \\ : * ? " < > |';
    } else if (nome === '.' || nome === '..') {
      erro = 'Nome inválido.';
    }

    if (erro) {
      erroNovaPasta.textContent = erro;
      erroNovaPasta.hidden = false;
      nomeNovaPasta.focus();
      return;
    }

    if (!pastaAtual || !pastaGravavel) {
      erroNovaPasta.textContent = 'Esta pasta é somente leitura.';
      erroNovaPasta.hidden = false;
      return;
    }

    erroNovaPasta.textContent = '';
    erroNovaPasta.hidden = true;
    cancelarNovaPasta.disabled = true;
    confirmarNovaPasta.disabled = true;
    confirmarNovaPasta.textContent = 'Criando...';

    try {
      const dados = new FormData();
      dados.set('pai', pastaAtual);
      dados.set('nome', nome);
      const resposta = await fetch('/config/pastas/criar', {
        method: 'POST',
        body: dados,
        credentials: 'same-origin',
      });
      let resultado = {};
      try {
        const json = await resposta.json();
        if (json && typeof json === 'object') {
          resultado = json;
        }
      } catch (falhaJson) {
        if (resposta.ok) {
          throw new Error('O Radar respondeu com dados inválidos ao criar a pasta.');
        }
      }

      if (!resposta.ok) {
        const mensagensPorStatus = {
          403: 'Acesso permitido apenas neste computador.',
          422: 'Dados inválidos.',
          500: 'Erro inesperado ao criar a pasta.',
        };
        throw new Error(
          resultado.erro || mensagensPorStatus[resposta.status]
            || `Não foi possível criar a pasta (erro ${resposta.status}).`,
        );
      }
      if (typeof resultado.caminho !== 'string' || !resultado.caminho) {
        throw new Error('O Radar não informou onde a pasta foi criada.');
      }

      modalNovaPasta.close();
      nomeNovaPasta.value = '';
      await carregarPasta(resultado.caminho);
    } catch (falha) {
      console.error('Falha ao criar pasta:', falha);
      erroNovaPasta.textContent = falha instanceof Error
        ? falha.message
        : 'Não foi possível criar a pasta.';
      erroNovaPasta.hidden = false;
    } finally {
      if (modalNovaPasta.open) {
        cancelarNovaPasta.disabled = false;
        confirmarNovaPasta.disabled = false;
        confirmarNovaPasta.textContent = 'Criar';
      }
    }
  });
})();