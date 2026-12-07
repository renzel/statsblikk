(() => {
  const bar = document.querySelector("[data-filter-bar]");
  if (!bar) return;

  const cards = Array.from(document.querySelectorAll("[data-card]"));
  const searchInput = bar.querySelector("[data-filter-search]");
  const stageButtons = Array.from(bar.querySelectorAll("[data-filter-stage]"));
  const topicButtons = Array.from(bar.querySelectorAll("[data-filter-topic]"));
  const statusEl = bar.querySelector("[data-filter-status]");
  const minorGroup = document.querySelector("[data-minor-group]");
  const minorCountEl = document.querySelector("[data-minor-count]");

  let activeStage = "";
  let activeTopic = "";
  let query = "";

  function apply() {
    let visible = 0;
    let minorVisible = 0;
    const filtering = Boolean(activeStage || activeTopic || query);

    for (const card of cards) {
      const stageOk = !activeStage || card.dataset.stage === activeStage;
      const topics = (card.dataset.topics || "").split(/\s+/).filter(Boolean);
      const topicOk = !activeTopic || topics.includes(activeTopic);
      const searchOk = !query || (card.dataset.search || "").includes(query);
      const show = stageOk && topicOk && searchOk;

      card.classList.toggle("is-hidden", !show);
      if (show) {
        visible += 1;
        if (minorGroup && minorGroup.contains(card)) minorVisible += 1;
      }
    }

    if (minorGroup) {
      minorGroup.classList.toggle("is-hidden", minorVisible === 0);
      if (minorCountEl) minorCountEl.textContent = String(minorVisible);
      if (filtering && minorVisible > 0) minorGroup.open = true;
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

  for (const btn of topicButtons) {
    btn.addEventListener("click", () => {
      activeTopic = btn.dataset.filterTopic || "";
      topicButtons.forEach((b) => b.classList.toggle("active", b === btn));
      apply();
    });
  }

  if (searchInput) {
    searchInput.addEventListener("input", () => {
      query = searchInput.value.trim().toLowerCase();
      apply();
    });
  }
})();
