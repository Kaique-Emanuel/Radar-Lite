(() => {
  const modaisPorNome = {
    interesses: 'modal-interesses',
    config: 'modal-config',
    pregoes: 'modal-pregoes',
  };
  const modalInicial = modaisPorNome[document.body.dataset.abrir];
  if (modalInicial) {
    document.getElementById(modalInicial)?.showModal();
  }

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

    if (event.target instanceof HTMLDialogElement) {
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
