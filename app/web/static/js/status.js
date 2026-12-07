(() => {
  const painel = document.getElementById('painel-status');
  const texto = document.getElementById('status-texto');
  const botao = painel?.querySelector('[data-acao="atualizar-agora"]');
  if (!painel || !texto || !botao) {
    return;
  }

  let consultando = false;
  let polling = false;
  let iniciouEm = null;
  const TEMPO_LIMITE = 15 * 60 * 1000;

  function dataLocal(valor, opcoes) {
    if (!valor) {
      return '—';
    }
    const data = new Date(valor);
    return Number.isNaN(data.getTime()) ? '—' : data.toLocaleString('pt-BR', opcoes);
  }

  function renderizar(status) {
    if (status.estado === 'rodando') {
      if (iniciouEm === null) {
        const instante = status.inicio ? new Date(status.inicio).getTime() : NaN;
        iniciouEm = Number.isFinite(instante) ? instante : Date.now();
      }
      if (Date.now() - iniciouEm > TEMPO_LIMITE) {
        texto.textContent = 'A verificação está demorando. Se continuar, reinicie o programa.';
        botao.disabled = false;
      } else {
        const progresso = status.progresso || {};
        texto.textContent = 'Verificando agora... ' + (
          progresso.etapa === 'coletando'
            ? `coletando ${progresso.dia || ''}, página ${progresso.pagina ?? '?'}/${progresso.total ?? '?'}`
            : 'enviando avisos'
        );
        botao.disabled = true;
      }
      return;
    }
    iniciouEm = null;
    botao.disabled = false;
    if (status.carga === 'rodando') {
      texto.textContent = 'Carregando as licitações iniciais (pode levar vários minutos)...';
      return;
    }
    if (status.erro) {
      texto.textContent = 'A última verificação falhou. Tente de novo.';
      return;
    }

    const resumo = status.resumo || {};
    texto.textContent = `Última verificação: ${dataLocal(status.fim, {
      day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
    })} · ${resumo.novas ?? 0} novas · ${resumo.enviados ?? 0} avisos enviados · Próxima: ${dataLocal(status.proxima, {
      hour: '2-digit', minute: '2-digit',
    })}`;
    if (resumo.restantes > 0) {
      texto.textContent += ` Faltam ${resumo.restantes} avisos: saem na próxima verificação.`;
    }
    if (resumo.coleta_completa === false) {
      texto.textContent += ' Coleta parcial: continua na próxima verificação.';
    }
    if (resumo.falha_telegram) {
      texto.textContent += ' Não consegui enviar ao Telegram.';
    }
    botao.disabled = false;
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
        return;
      }
      const status = await resposta.json();
      if (polling && status.estado === 'ocioso') {
        window.location.reload();
        return;
      }
      renderizar(status);
      if (status.estado === 'rodando') {
        polling = true;
        window.setTimeout(consultarStatus, 3000);
      } else {
        polling = false;
      }
    } catch (erro) {
      texto.textContent = 'Não foi possível consultar o status.';
      if (polling) {
        window.setTimeout(consultarStatus, 3000);
      }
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
      texto.textContent = 'Verificando agora...';
      polling = true;
      window.setTimeout(consultarStatus, 3000);
    } catch (erro) {
      texto.textContent = 'Não foi possível iniciar a verificação.';
      botao.disabled = false;
    }
  });

  consultarStatus();
})();
