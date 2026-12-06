// Likes-per-month chart: shows a month's name and song count above its bar on
// hover, tap or keyboard focus. Delegated from document, so it keeps working
// after htmx swaps or a page refresh.
(function () {
  function show(slot) {
    var wrap = slot.closest(".chart-wrap");
    var tip = wrap && wrap.querySelector(".chart-tip");
    if (!tip) return;
    document.querySelectorAll(".chart .slot.active").forEach(function (s) {
      s.classList.remove("active");
    });
    slot.classList.add("active");
    tip.textContent = slot.getAttribute("data-tip");
    tip.hidden = false;
    var box = wrap.getBoundingClientRect();
    var bar = slot.querySelector(".bar").getBoundingClientRect();
    var center = bar.left + bar.width / 2 - box.left;
    var half = tip.offsetWidth / 2;
    tip.style.left = Math.min(Math.max(center, half), box.width - half) + "px";
    tip.style.top = bar.top - box.top + "px";
  }

  function hide(wrap) {
    var tip = wrap && wrap.querySelector(".chart-tip");
    if (tip) tip.hidden = true;
    if (wrap) wrap.querySelectorAll(".slot.active").forEach(function (s) {
      s.classList.remove("active");
    });
  }

  document.addEventListener("pointerover", function (e) {
    var slot = e.target.closest && e.target.closest(".chart .slot");
    if (slot) show(slot);
  });
  document.addEventListener("pointerout", function (e) {
    var wrap = e.target.closest && e.target.closest(".chart-wrap");
    if (wrap && !wrap.contains(e.relatedTarget)) hide(wrap);
  });
  document.addEventListener("focusin", function (e) {
    var slot = e.target.closest && e.target.closest(".chart .slot");
    if (slot) show(slot);
  });
  document.addEventListener("focusout", function (e) {
    var wrap = e.target.closest && e.target.closest(".chart-wrap");
    if (wrap && !wrap.contains(e.relatedTarget)) hide(wrap);
  });
})();
