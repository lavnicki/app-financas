// O htmx 2 descarta respostas 4xx. As telas que devolvem a página HTML com a mensagem de erro
// marcam a resposta com X-Finapp-Erro-Html: 1; só essas são trocadas (404, 409 e 422).
document.addEventListener("htmx:beforeSwap", function (evento) {
  var detalhe = evento.detail;
  var xhr = detalhe.xhr;
  if (
    xhr &&
    xhr.getResponseHeader("X-Finapp-Erro-Html") === "1" &&
    [404, 409, 422].indexOf(xhr.status) !== -1
  ) {
    detalhe.shouldSwap = true;
    detalhe.isError = false;
  }
});
