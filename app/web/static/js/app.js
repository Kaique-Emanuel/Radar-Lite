(() => {
  const modaisPorNome = {
    interesses: 'modal-interesses',
    config: 'modal-config',
    pregoes: 'modal-pregoes',
    cadastro: 'modal-cadastro',
  };
  const modalInicial = modaisPorNome[document.body.dataset.abrir];
  if (modalInicial) {
    document.getElementById(modalInicial)?.showModal();
  } else if (document.body.dataset.cadastroAuto === '1') {
    document.getElementById('modal-cadastro')?.showModal();
  }

  document.querySelectorAll('dialog[data-cadastro-bloqueado="1"]').forEach((dialogo) => {
    dialogo.addEventListener('cancel', (event) => event.preventDefault());
  });

  document.addEventListener('click', async (event) => {
    if (!(event.target instanceof Element)) {
      return;
    }

    const encerrar = event.target.closest('[data-acao="encerrar"]');
    if (encerrar) {
      if (!window.confirm('Encerrar o Radar?')) {
        return;
      }

      async function solicitarEncerramento(forcar) {
        const dados = new FormData();
        dados.set('forcar', forcar ? '1' : '');
        const resposta = await fetch('/sistema/encerrar', {
          method: 'POST',
          body: dados,
          credentials: 'same-origin',
        });
        if (!resposta.ok) {
          throw new Error('Falha ao encerrar');
        }
        return resposta.json();
      }

      try {
        let resultado = await solicitarEncerramento(false);
        if (resultado.motivo === 'ocupado'
            && window.confirm('Há uma verificação em andamento. Encerrar mesmo assim?')) {
          resultado = await solicitarEncerramento(true);
        }
        if (resultado.ok) {
          document.body.textContent = 'Radar encerrado. Você já pode fechar esta aba.';
        } else if (resultado.motivo === 'indisponivel') {
          window.alert('Disponível apenas no programa instalado.');
        }
      } catch (erro) {
        window.alert('Não foi possível encerrar o Radar.');
      }
      return;
    }

    const participar = event.target.closest('[data-acao="participar"]');
    if (participar) {
      const modal = document.getElementById('modal-participar');
      const formulario = modal?.querySelector('form');
      const licitacao = formulario?.querySelector('[name="licitacao_id"]');
      const sessao = formulario?.querySelector('[name="sessao_em"]');
      if (licitacao && sessao) {
        licitacao.value = participar.dataset.licitacaoId || '';
        sessao.value = participar.dataset.sugestao || '';
        modal.showModal();
      }
      return;
    }

    const abrir = event.target.closest('[data-abrir-modal]');
    if (abrir) {
      document.getElementById(abrir.dataset.abrirModal)?.showModal();
      return;
    }

    const fechar = event.target.closest('[data-fechar-modal]');
    if (fechar) {
      fechar.closest('dialog')?.close();
      return;
    }

    const configurarDepois = event.target.closest('[data-configurar-depois]');
    if (configurarDepois) {
      configurarDepois.closest('dialog')?.close();
      return;
    }

    if (event.target instanceof HTMLDialogElement) {
      if (event.target.dataset.cadastroBloqueado === '1') {
        return;
      }
      event.target.close();
    }
  });

  document.addEventListener('submit', (event) => {
    const formulario = event.target.closest('form[data-confirmar]');
    if (formulario && !window.confirm(formulario.dataset.confirmar)) {
      event.preventDefault();
    }
  });

  document.addEventListener('change', (event) => {
    const campo = event.target.closest('[data-auto-enviar]');
    if (campo?.form) {
      campo.form.submit();
    }
  });
})();

(() => {
  const formularios = [...document.querySelectorAll('form[data-busca-form]')];
  const dialogo = document.getElementById('modal-confirmar-apagar');
  const texto = document.getElementById('texto-confirmar-apagar');
  const erro = document.getElementById('erro-previa-apagar');
  const confirmar = dialogo?.querySelector('[data-confirmar-apagar]');
  const cancelar = dialogo?.querySelector('[data-cancelar-apagar]');
  const numeroPtBr = new Intl.NumberFormat('pt-BR');

  if (!formularios.length || !dialogo || !texto || !erro || !confirmar || !cancelar) {
    return;
  }

  let formularioAtivo = null;
  let botaoOrigem = null;

  document.addEventListener('submit', async (event) => {
    if (!(event.target instanceof HTMLFormElement)
        || !formularios.includes(event.target)) {
      return;
    }
    const formulario = event.target;
    const campoConfirmacao = formulario.querySelector('[name="confirmar_apagar"]');
    if (!campoConfirmacao) {
      return;
    }
    if (formulario.dataset.confirmarEnvio === '1') {
      delete formulario.dataset.confirmarEnvio;
      return;
    }

    event.preventDefault();
    erro.hidden = true;
    erro.textContent = '';
    formularioAtivo = formulario;
    botaoOrigem = event.submitter;

    try {
      const resposta = await fetch('/config/busca/previa', {
        method: 'POST',
        body: new FormData(formulario),
        credentials: 'same-origin',
      });
      let dados;
      try {
        dados = await resposta.json();
      } catch {
        throw new Error('Não foi possível calcular a prévia. Tente novamente.');
      }
      if (!resposta.ok) {
        throw new Error(dados.erro || 'Não foi possível calcular a prévia.');
      }

      if (!dados.total_apagar) {
        campoConfirmacao.value = '';
        formulario.dataset.confirmarEnvio = '1';
        formulario.requestSubmit(botaoOrigem || undefined);
        return;
      }

      const modalidades = dados.por_modalidade
        .filter((item) => item.apagar > 0)
        .map((item) => ({
          quantidade: numeroPtBr.format(item.apagar),
          nome: item.nome,
        }));
      const descricaoModalidades = modalidades.length === 1
        ? `de ${modalidades[0].nome}`
        : `: ${modalidades.map((item) => `${item.quantidade} de ${item.nome}`).join('; ')}`;
      const uf = formulario.elements.namedItem('uf').value;
      const outrasUfs = uf
        ? dados.por_uf
          .filter((item) => item.uf !== uf)
          .reduce((total, item) => total + item.apagar, 0)
        : 0;
      const totalApagar = Number(dados.total_apagar) || 0;
      const preservadas = Number(dados.total_preservadas) || 0;
      const outrasUfsTexto = outrasUfs
        ? ` (e ${numeroPtBr.format(outrasUfs)} de outra${outrasUfs === 1 ? '' : 's'} UF${outrasUfs === 1 ? '' : 's'})`
        : '';
      const frasePreservadas = preservadas === 1
        ? '1 licitação em Meus pregões será mantida.'
        : `${numeroPtBr.format(preservadas)} licitações em Meus pregões serão mantidas.`;
      texto.textContent = `Serão apagadas ${numeroPtBr.format(totalApagar)} `
        + `${totalApagar === 1 ? 'licitação' : 'licitações'} `
        + `${descricaoModalidades}${outrasUfsTexto}. `
        + `${frasePreservadas} Continuar?`;
      dialogo.showModal();
    } catch (falha) {
      erro.textContent = falha instanceof Error
        ? falha.message
        : 'Não foi possível calcular a prévia. Tente novamente.';
      erro.hidden = false;
      erro.focus();
    }
  });

  cancelar.addEventListener('click', () => dialogo.close());
  confirmar.addEventListener('click', () => {
    if (!formularioAtivo) {
      return;
    }
    const campoConfirmacao = formularioAtivo.querySelector('[name="confirmar_apagar"]');
    if (!campoConfirmacao) {
      return;
    }
    campoConfirmacao.value = '1';
    dialogo.close();
    formularioAtivo.dataset.confirmarEnvio = '1';
    formularioAtivo.requestSubmit(botaoOrigem || undefined);
  });
})();

(() => {
  document.querySelectorAll('[data-aviso-demora]').forEach((aviso) => {
    const formulario = aviso.closest('form');
    const estado = formulario?.elements.namedItem('uf');
    if (!(estado instanceof HTMLSelectElement)) {
      return;
    }

    function atualizarAviso() {
      const modalidadesMarcadas = formulario.querySelectorAll(
        'input[name="modalidades"]:checked',
      ).length;
      aviso.hidden = Boolean(estado.value) && modalidadesMarcadas < 3;
    }

    formulario.addEventListener('change', atualizarAviso);
    atualizarAviso();
  });
})();

(() => {
  const botaoTema = document.getElementById('botaoTema');
  const html = document.documentElement;
  const CHAVE_TEMA = 'radar_tema';

  function aplicarTema(tema) {
    if (tema === 'claro') {
      html.setAttribute('data-tema', 'claro');
      if (botaoTema) {
        botaoTema.textContent = '🌙 Tema escuro';
        botaoTema.setAttribute('aria-pressed', 'true');
      }
    } else {
      html.removeAttribute('data-tema');
      if (botaoTema) {
        botaoTema.textContent = '☀️ Tema branco';
        botaoTema.setAttribute('aria-pressed', 'false');
      }
    }
  }

  aplicarTema(localStorage.getItem(CHAVE_TEMA) || 'escuro');

  if (botaoTema) {
    botaoTema.addEventListener('click', () => {
      const proximo = html.getAttribute('data-tema') === 'claro' ? 'escuro' : 'claro';
      localStorage.setItem(CHAVE_TEMA, proximo);
      aplicarTema(proximo);
    });
  }
})();

(() => {
  function fecharTodosSelects(exceto = null) {
    document.querySelectorAll('.select-custom.aberto').forEach((wrapper) => {
      if (wrapper !== exceto) {
        wrapper.classList.remove('aberto');
        wrapper.querySelector('.select-custom__botao')?.setAttribute('aria-expanded', 'false');
      }
    });
  }

  function inicializarSelectCustom(select) {
    if (select.dataset.customizado === '1') {
      return;
    }
    select.dataset.customizado = '1';

    const wrapper = document.createElement('div');
    wrapper.className = 'select-custom';

    const botao = document.createElement('button');
    botao.type = 'button';
    botao.className = 'select-custom__botao';
    botao.setAttribute('aria-haspopup', 'listbox');
    botao.setAttribute('aria-expanded', 'false');

    const texto = document.createElement('span');
    texto.className = 'select-custom__texto';

    const seta = document.createElement('span');
    seta.className = 'select-custom__seta';
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('width', '16');
    svg.setAttribute('height', '16');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2.2');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    svg.setAttribute('aria-hidden', 'true');
    const polilinha = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
    polilinha.setAttribute('points', '6 9 12 15 18 9');
    svg.appendChild(polilinha);
    seta.appendChild(svg);

    botao.append(texto, seta);

    const menu = document.createElement('div');
    menu.className = 'select-custom__menu';
    menu.setAttribute('role', 'listbox');

    function sincronizarOpcoes() {
      menu.replaceChildren();
      const opcaoAtual = select.options[select.selectedIndex];
      texto.textContent = opcaoAtual ? opcaoAtual.textContent : '';

      Array.from(select.options).forEach((opt, idx) => {
        const item = document.createElement('button');
        item.type = 'button';
        item.className = 'select-custom__opcao';
        item.setAttribute('role', 'option');
        item.textContent = opt.textContent;
        if (idx === select.selectedIndex) {
          item.classList.add('selecionada');
          item.setAttribute('aria-selected', 'true');
        }

        item.addEventListener('click', (e) => {
          e.stopPropagation();
          select.selectedIndex = idx;
          sincronizarOpcoes();
          fecharTodosSelects();
          select.dispatchEvent(new Event('change', { bubbles: true }));
        });

        menu.appendChild(item);
      });
    }

    botao.addEventListener('click', (e) => {
      e.stopPropagation();
      const vaiAbrir = !wrapper.classList.contains('aberto');
      fecharTodosSelects(wrapper);
      wrapper.classList.toggle('aberto', vaiAbrir);
      botao.setAttribute('aria-expanded', String(vaiAbrir));
    });

    select.addEventListener('change', sincronizarOpcoes);

    // Mantém o select funcional no formulário, mas oculto visualmente
    select.classList.add('select-custom__nativo');

    select.parentNode.insertBefore(wrapper, select);
    wrapper.append(select, botao, menu);
    sincronizarOpcoes();
  }

  document.querySelectorAll('select.campo').forEach(inicializarSelectCustom);

  document.addEventListener('click', () => fecharTodosSelects());
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      fecharTodosSelects();
    }
  });
})();
