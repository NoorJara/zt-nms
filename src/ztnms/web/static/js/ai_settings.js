// Changing the engine clears the server address: a URL typed for one engine is never valid for another.
(function () {
  var select = document.getElementById("ai-backend");
  var url = document.querySelector("input[name=base_url]");
  if (!select || !url) return;
  select.addEventListener("change", function () {
    url.value = "";
  });
})();
