// Hero "Near you" card: swap in the visitor's city when the browser's time
// zone is one Rally serves. Any other zone, missing data or an error keeps the
// server-rendered default. Uses textContent only; never logs or fetches.
(function () {
  "use strict";
  try {
    var dataNode = document.getElementById("hero-card-data");
    if (!dataNode || typeof Intl === "undefined" || !Intl.DateTimeFormat) {
      return;
    }
    var zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    var card = JSON.parse(dataNode.textContent);
    if (!card || typeof zone !== "string") {
      return;
    }
    var byZone = card.byTimeZone;
    if (!byZone || !Object.prototype.hasOwnProperty.call(byZone, zone)) {
      return;
    }
    var entry = byZone[zone];
    var badgeText = card.nearYouBadge;
    if (!entry || typeof entry.name !== "string" || typeof entry.line !== "string" ||
        typeof badgeText !== "string") {
      return;
    }
    var badge = document.querySelector('[data-hero-card="badge"]');
    var name = document.querySelector('[data-hero-card="name"]');
    var line = document.querySelector('[data-hero-card="line"]');
    if (!badge || !name || !line) {
      return;
    }
    badge.textContent = badgeText;
    name.textContent = entry.name;
    line.textContent = entry.line;
  } catch (error) {
    // Keep the default card; stay silent so the console remains empty.
  }
})();
