// Capítulos del video tutorial (tutorial.html): cada botón salta a su segundo y reproduce.
(function () {
  var video = document.querySelector(".tutorial__video");
  if (!video) return;
  var botones = Array.prototype.slice.call(document.querySelectorAll("[data-segundo]"));
  botones.forEach(function (b) {
    b.addEventListener("click", function () {
      var s = Number(b.dataset.segundo);
      function ir() { video.currentTime = s; }
      if (video.readyState) ir();
      else video.addEventListener("loadedmetadata", ir, { once: true });
      var p = video.play();
      if (p) p.catch(function () {});
      video.scrollIntoView({ block: "nearest" });
    });
  });
  video.addEventListener("timeupdate", function () {
    var actual = -1;
    botones.forEach(function (b, i) { if (video.currentTime >= Number(b.dataset.segundo)) actual = i; });
    botones.forEach(function (b, i) {
      if (i === actual) b.setAttribute("aria-current", "true"); else b.removeAttribute("aria-current");
    });
  });
})();
