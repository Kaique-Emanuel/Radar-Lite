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
  const nomeNovaPasta = document.getElementById('nomeNovaPasta');
  let atalhosCarregados = false;
  let pastaAtual = null;
  let pastaPai = null;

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
      escolherPasta.disabled = !dados.gravavel;
      criarPasta.disabled = !dados.gravavel;
      criarPasta.title = dados.gravavel ? '' : 'Esta pasta é somente leitura.';
      semPermissaoPasta.hidden = dados.gravavel;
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
        conteudoNavegacao.hidden = true;
        limparErro();
      }
    } else if (botao.id === 'escolherPasta') {
      if (pastaAtual) {
        document.getElementById('campoPasta').value = pastaAtual;
        painel.hidden = true;
      }
    } else if (botao.id === 'criarPasta') {
      if (!pastaAtual) {
        return;
      }
      if (!nomeNovaPasta.value.trim()) {
        mostrarErro('Digite um nome para a nova pasta.');
        nomeNovaPasta.focus();
        return;
      }
      limparErro();
      const dados = new FormData();
      dados.set('pai', pastaAtual);
      dados.set('nome', nomeNovaPasta.value);
      try {
        const resposta = await fetch('/config/pastas/criar', { method: 'POST', body: dados });
        let resultado = {};
        try {
          const json = await resposta.json();
          resultado = json && typeof json === 'object' ? json : {};
        } catch {
          resultado = {};
        }
        if (!resposta.ok) {
          const mensagensPorStatus = {
            403: 'Acesso permitido apenas neste computador.',
            422: 'Confira o nome e a pasta e tente novamente.',
            500: 'Ocorreu um erro ao criar a pasta. Tente novamente.',
          };
          mostrarErro(
            resposta.status === 403
              ? mensagensPorStatus[403]
              : resultado.erro || mensagensPorStatus[resposta.status]
                || `Não foi possível criar a pasta (erro ${resposta.status}).`,
          );
          return;
        }
        nomeNovaPasta.value = '';
        await carregarPasta(resultado.caminho);
      } catch (erro) {
        mostrarErro('Não foi possível criar a pasta.');
      }
    }
  });
})();