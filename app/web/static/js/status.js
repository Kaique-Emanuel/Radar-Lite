(() => {
  const painel = document.getElementById('painel-status');
  const texto = document.getElementById('status-texto');
  const botao = painel?.querySelector('[data-acao="atualizar-agora"]');
  const botaoTentarCarga = painel?.querySelector('[data-acao="tentar-carga"]');
  const widgets = [...document.querySelectorAll('[data-status-widget]')];
  if (!painel || !texto || !botao) {
    return;
  }

  const numero = new Intl.NumberFormat('pt-BR');
  const TEMPO_ESPERA_INICIO = 30 * 1000;
  let consultando = false;
  let operacaoVista = false;
  let aguardandoManual = false;
  let inicioManual = null;
  let polling = false;

  function dataLocal(valor, opcoes) {
    if (!valor) {
      return '—';
    }
    const data = new Date(valor);
    return Number.isNaN(data.getTime()) ? '—' : data.toLocaleString('pt-BR', opcoes);
  }

  function formatarQuantidade(valor) {
    return numero.format(Math.max(0, Number(valor) || 0));
  }

  function textoRetentativa(status) {
    const instante = status.carga_proxima_tentativa
      ? new Date(status.carga_proxima_tentativa).getTime()
      : NaN;
    if (!Number.isFinite(instante)) {
      return '';
    }
    const segundos = Math.max(0, Math.ceil((instante - Date.now()) / 1000));
    const minutos = Math.ceil(segundos / 60);
    const espera = minutos > 0
      ? `${formatarQuantidade(minutos)} min`
      : 'menos de 1 min';
    const tentativa = Number(status.carga_tentativa) || 1;
    return ` Tentando de novo em ${espera} (tentativa ${formatarQuantidade(tentativa)}).`;
  }

  function exibirBotaoTentarCarga(exibir) {
    if (!botaoTentarCarga) {
      return;
    }
    botaoTentarCarga.hidden = !exibir;
    botaoTentarCarga.style.display = exibir ? '' : 'none';
  }

  function exibirBotaoAtualizar(exibir) {
    botao.hidden = !exibir;
    botao.style.display = exibir ? '' : 'none';
  }

  function textoEta(progresso) {
    if (progresso.eta_segundos === null || progresso.eta_segundos === undefined) {
      return 'calculando…';
    }
    const minutos = Math.ceil(progresso.eta_segundos / 60);
    const tempo = minutos === 0
      ? 'menos de 1 min'
      : `~${formatarQuantidade(minutos)} min`;
    const restante = minutos === 1 ? 'restante' : 'restantes';
    return `${progresso.eta_pelo_menos ? 'pelo menos ' : ''}${tempo} ${restante}`;
  }

  function etapaAmigavel(progresso) {
    if (progresso.etapa === 'recuperacao') {
      return `Recuperando ${progresso.dia || 'dia anterior'}`;
    }
    return {
      carga: 'Carregando licitações abertas',
      coletando: 'Verificando novidades de hoje',
      enviando: 'Enviando avisos',
    }[progresso.etapa] || 'Preparando operação';
  }

  function textoDetalhe(progresso) {
    const partes = [];
    if (progresso.modalidade) {
      partes.push(progresso.modalidade);
    }
    if (progresso.pagina !== null && progresso.pagina !== undefined) {
      const atual = formatarQuantidade(progresso.pagina);
      const total = progresso.total_fase > 0
        ? `/${formatarQuantidade(progresso.total_fase)}`
        : '';
      partes.push(`página ${atual}${total}`);
    }
    const recebidas = Number(progresso.recebidas) || 0;
    partes.push(
      `${formatarQuantidade(recebidas)} recebida${recebidas === 1 ? '' : 's'}`,
    );
    const gravadas = Number(progresso.gravadas) || 0;
    partes.push(
      `${formatarQuantidade(gravadas)} gravada${gravadas === 1 ? '' : 's'}`,
    );
    partes.push(textoEta(progresso));
    return partes.join(' · ');
  }

  function atualizarWidgets(progresso, ativo, aguardandoCarga) {
    widgets.forEach((widget) => {
      widget.hidden = !ativo && !aguardandoCarga;
      if (widget.hidden) {
        return;
      }

      const etapa = widget.querySelector('[data-status-etapa]');
      const barra = widget.querySelector('[data-status-barra]');
      const preenchimento = barra?.querySelector('.status-progresso__preenchimento');
      const detalhe = widget.querySelector('[data-status-detalhe]');
      const percentualTexto = widget.querySelector('[data-status-percentual]');
      const percentual = Math.min(100, Math.max(0, Number(progresso.percentual) || 0));
      const estimado = progresso.estimado === true;

      if (etapa) {
        etapa.textContent = aguardandoCarga && !ativo
          ? 'Preparando carga inicial'
          : etapaAmigavel(progresso);
      }
      if (barra) {
        barra.setAttribute('aria-valuenow', String(percentual));
        barra.setAttribute(
          'aria-valuetext',
          `${formatarQuantidade(Math.round(percentual))}%${estimado ? ' estimado' : ''}`,
        );
      }
      if (preenchimento) {
        preenchimento.style.width = `${percentual}%`;
      }
      if (detalhe) {
        detalhe.textContent = aguardandoCarga && !ativo
          ? 'Aguardando início da carga...'
          : textoDetalhe(progresso);
      }
      if (percentualTexto) {
        percentualTexto.textContent = `${formatarQuantidade(Math.round(percentual))}%`
          + (estimado ? ' estimado' : '');
      }
    });
  }

  function renderizar(status) {
    const progresso = status.progresso || {};
    const cargaRodando = status.carga === 'rodando';
    const operacaoRodando = status.estado === 'rodando' || cargaRodando;
    const aguardandoCarga = status.carga_pendente === true;

    if (cargaRodando) {
      operacaoVista = true;
      aguardandoManual = false;
      texto.textContent = 'Há uma carga em andamento';
      exibirBotaoAtualizar(false);
      exibirBotaoTentarCarga(false);
      atualizarWidgets(progresso, true, false);
      return;
    }

    if (status.carga === 'erro' || aguardandoCarga) {
      atualizarWidgets(progresso, false, false);
      texto.textContent = status.carga === 'erro'
        ? `Não consegui carregar as licitações do PNCP.${textoRetentativa(status)}`
        : 'A carga inicial está começando...';
      exibirBotaoAtualizar(false);
      if (botaoTentarCarga) {
        exibirBotaoTentarCarga(true);
        botaoTentarCarga.disabled = status.estado === 'rodando';
        botaoTentarCarga.textContent = 'Tentar novamente';
      }
      exibirBotaoAtualizar(false);
      return;
    }

    if (status.busca_definida !== true) {
      atualizarWidgets(progresso, false, false);
      texto.textContent = 'Configure sua busca para iniciar as verificações.';
      exibirBotaoAtualizar(false);
      exibirBotaoTentarCarga(false);
      return;
    }

    exibirBotaoTentarCarga(false);
    if (operacaoRodando) {
      operacaoVista = true;
      aguardandoManual = false;
      texto.textContent = 'Operação em andamento.';
      exibirBotaoAtualizar(true);
      botao.disabled = true;
      botao.textContent = 'Há uma operação em andamento';
      atualizarWidgets(progresso, true, false);
      return;
    }

    exibirBotaoAtualizar(true);
    botao.disabled = false;
    botao.textContent = 'Atualizar agora';
    atualizarWidgets(progresso, false, false);
    if (status.erro) {
      texto.textContent = `A última verificação falhou: ${status.erro}. Tente de novo.`;
      return;
    }

    const resumo = status.resumo || {};
    texto.textContent = `Última verificação: ${dataLocal(status.fim, {
      day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
    })} · ${formatarQuantidade(resumo.novas ?? 0)} novas · `
      + `${formatarQuantidade(resumo.enviados ?? 0)} avisos enviados · Próxima: `
      + dataLocal(status.proxima, {hour: '2-digit', minute: '2-digit'});
    if (resumo.restantes > 0) {
      texto.textContent += ` Faltam ${formatarQuantidade(resumo.restantes)} avisos: saem na próxima verificação.`;
    }
    if (resumo.coleta_completa === false) {
      texto.textContent += ' Coleta parcial: continua na próxima verificação.';
    }
    if (resumo.falha_telegram) {
      texto.textContent += ' Não consegui enviar ao Telegram.';
    }
  }

  async function consultarStatus() {
    if (consultando) {
      return;
    }
    consultando = true;
    try {
      const resposta = await fetch('/ciclo/status', {credentials: 'same-origin'});
      if (!resposta.ok) {
        texto.textContent = 'Não foi possível consultar o status.';
        window.setTimeout(consultarStatus, polling ? 1500 : 3000);
        return;
      }
      const status = await resposta.json();
      if (operacaoVista && status.estado === 'ocioso' && status.carga !== 'rodando') {
        window.location.reload();
        return;
      }
      renderizar(status);

      const ativo = status.estado === 'rodando' || status.carga === 'rodando';
      if (ativo) {
        polling = true;
        window.setTimeout(consultarStatus, 1500);
      } else if (status.carga === 'erro') {
        polling = false;
        aguardandoManual = false;
        window.setTimeout(consultarStatus, 3000);
      } else if (status.carga_pendente || (
        aguardandoManual && Date.now() - inicioManual < TEMPO_ESPERA_INICIO
      )) {
        polling = true;
        window.setTimeout(consultarStatus, 1500);
      } else {
        polling = false;
        aguardandoManual = false;
        window.setTimeout(consultarStatus, 3000);
      }
    } catch (erro) {
      texto.textContent = 'Não foi possível consultar o status.';
      window.setTimeout(consultarStatus, polling ? 1500 : 3000);
    } finally {
      consultando = false;
    }
  }

  document.addEventListener('click', async (event) => {
    if (!(event.target instanceof Element)) {
      return;
    }
    const acao = event.target.closest('[data-acao="atualizar-agora"]');
    if (acao !== botao) {
      return;
    }
    botao.disabled = true;
    try {
      const resposta = await fetch('/ciclo/executar', {
        method: 'POST',
        credentials: 'same-origin',
      });
      if (!resposta.ok) {
        texto.textContent = 'Não foi possível iniciar a verificação.';
        botao.disabled = false;
        return;
      }
      const resultado = await resposta.json();
      if (!resultado.iniciado) {
        texto.textContent = 'Já há uma verificação em andamento.';
        botao.disabled = false;
        return;
      }
      texto.textContent = 'Verificação iniciando...';
      polling = true;
      aguardandoManual = true;
      inicioManual = Date.now();
      window.setTimeout(consultarStatus, 1500);
    } catch (erro) {
      texto.textContent = 'Não foi possível iniciar a verificação.';
      botao.disabled = false;
    }
  });

  botaoTentarCarga?.addEventListener('click', async () => {
    botaoTentarCarga.disabled = true;
    texto.textContent = 'Solicitando nova tentativa da carga...';
    try {
      const resposta = await fetch('/ciclo/carga/tentar', {
        method: 'POST',
        credentials: 'same-origin',
      });
      const resultado = await resposta.json();
      if (!resposta.ok || !resultado.iniciado) {
        throw new Error(resultado.erro || 'Não foi possível iniciar a carga.');
      }
      polling = true;
      window.setTimeout(consultarStatus, 1500);
    } catch (falha) {
      texto.textContent = falha instanceof Error
        ? falha.message
        : 'Não foi possível iniciar a carga.';
      botaoTentarCarga.disabled = false;
    }
  });

  consultarStatus();
})();
