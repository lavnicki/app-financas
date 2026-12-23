// Tema claro ou escuro. Carregado sem `defer`: aplica a escolha antes da primeira pintura.
(function () {
  "use strict";
  var raiz = document.documentElement;
  var CHAVE = "tema";

  function guardado() {
    try {
      return localStorage.getItem(CHAVE) === "light" ? "light" : "dark";
    } catch (e) {
      return "dark"; // armazenamento bloqueado: vale o padrão
    }
  }

  function aplicar(tema) {
    raiz.setAttribute("data-theme", tema);
    var botao = document.getElementById("tema");
    if (!botao) return;
    var destino = tema === "dark" ? "claro" : "escuro";
    botao.setAttribute("aria-label", "Usar tema " + destino);
    botao.title = "Usar tema " + destino;
    botao.hidden = false;
  }

  aplicar(guardado());
  document.addEventListener("DOMContentLoaded", function () {
    aplicar(guardado());
    document.getElementById("tema").addEventListener("click", function () {
      var novo = raiz.getAttribute("data-theme") === "dark" ? "light" : "dark";
      try {
        localStorage.setItem(CHAVE, novo);
      } catch (e) {
        // sem armazenamento, a troca vale só nesta página
      }
      aplicar(novo);
    });
  });
})();
