/* VeroMesh help pages: mark the page being read in the contents. */
"use strict";
(() => {
  const mark = () => {
    const id = location.hash.slice(1) || "start";
    for (const a of document.querySelectorAll(".help-contents a")) a.classList.toggle("on", a.getAttribute("href") === `#${id}`);
  };
  window.addEventListener("hashchange", mark);
  mark();
})();
