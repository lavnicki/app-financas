// Abre o Pluggy Connect (bundle local em /static/vendor) e cadastra o item no sucesso.
(function () {
  "use strict";
  var botao = document.getElementById("conectar");
  var aviso = document.getElementById("conectar-erro");
  if (!botao) return;

  function falhar(texto) {
    aviso.textContent = texto;
    aviso.hidden = false;
    botao.disabled = false;
  }

  function cadastrar(itemId) {
    return fetch("/conexoes", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: "itemId=" + encodeURIComponent(itemId),
    }).then(function (r) {
      if (!r.ok) throw new Error("cadastro");
      window.location.reload();
    });
  }

  // O modal do Pluggy Connect 2.10.1 cria um <style> sem o nonce e a CSP o bloqueia: a janela fica
  // sem tamanho e o "carregando" nunca some (#186). Só entre o clique e a abertura, todo <style>
  // criado por script recebe o nonce da página; HTML injetado não passa por aqui.
  function assinarEstilos(nonce) {
    var original = document.createElement;
    document.createElement = function (tag) {
      var el = original.apply(document, arguments);
      if (String(tag).toLowerCase() === "style") el.setAttribute("nonce", nonce);
      return el;
    };
    return function () {
      document.createElement = original;
    };
  }

  botao.addEventListener("click", function () {
    botao.disabled = true;
    aviso.hidden = true;
    var restaurar = function () {};
    fetch("/conexoes/token", { method: "POST" })
      .then(function (r) {
        if (!r.ok) throw new Error("token");
        return r.json();
      })
      .then(function (corpo) {
        restaurar = assinarEstilos(botao.dataset.cspNonce);
        return new window.PluggyConnect({
          connectToken: corpo.token,
          cspNonce: botao.dataset.cspNonce,
          onOpen: restaurar,
          onSuccess: function (dados) {
            var id = dados && dados.item && dados.item.id;
            if (!id) return falhar("Não foi possível cadastrar a conexão.");
            cadastrar(id).catch(function () {
              falhar("Não foi possível cadastrar a conexão.");
            });
          },
          onError: function () {
            falhar("Não foi possível conectar.");
          },
          onClose: function () {
            botao.disabled = false;
          },
        }).init();
      })
      .catch(function () {
        falhar("Não foi possível iniciar a conexão.");
      })
      .finally(function () {
        restaurar(); // também se o widget falhar antes de abrir
      });
  });
})();
