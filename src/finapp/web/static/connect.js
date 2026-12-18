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

  botao.addEventListener("click", function () {
    botao.disabled = true;
    aviso.hidden = true;
    fetch("/conexoes/token", { method: "POST" })
      .then(function (r) {
        if (!r.ok) throw new Error("token");
        return r.json();
      })
      .then(function (corpo) {
        new window.PluggyConnect({
          connectToken: corpo.token,
          cspNonce: botao.dataset.cspNonce,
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
      });
  });
})();
