(() => {
  const bar = document.querySelector("[data-filter-bar]");
  if (!bar) return;

  const cards = Array.from(document.querySelectorAll("[data-card]"));
  const searchInput = bar.querySelector("[data-filter-search]");
  const stageButtons = Array.from(bar.querySelectorAll("[data-filter-stage]"));
  const topicSelect = bar.querySelector("[data-filter-topic-select]");
  const statusEl = bar.querySelector("[data-filter-status]");

  let activeStage = "";
  let activeTopic = "";
  let query = "";

  const params = new URLSearchParams(window.location.search);
  if (params.get("q") && searchInput) {
    searchInput.value = params.get("q");
    query = searchInput.value.trim().toLowerCase();
  }

  function apply() {
    let visible = 0;
    const filtering = Boolean(activeStage || activeTopic || query);

    for (const card of cards) {
      const stageOk = !activeStage || card.dataset.stage === activeStage;
      const topics = (card.dataset.topics || "").split(/\s+/).filter(Boolean);
      const topicOk = !activeTopic || topics.includes(activeTopic);
      const searchOk = !query || (card.dataset.search || "").includes(query);
      const show = stageOk && topicOk && searchOk;

      card.classList.toggle("is-hidden", !show);
      if (show) visible += 1;
    }

    if (statusEl) {
      statusEl.textContent = filtering
        ? `Viser ${visible} av ${cards.length} saker.`
        : "";
    }
  }

  for (const btn of stageButtons) {
    btn.addEventListener("click", () => {
      activeStage = btn.dataset.filterStage || "";
      stageButtons.forEach((b) => b.classList.toggle("active", b === btn));
      apply();
    });
  }

  if (topicSelect) {
    topicSelect.addEventListener("change", () => {
      activeTopic = topicSelect.value;
      apply();
    });
  }

  if (searchInput) {
    searchInput.addEventListener("input", () => {
      query = searchInput.value.trim().toLowerCase();
      apply();
    });
  }

  if (query) apply();
})();
