"use strict";
// Guided demo tour: walks through the four screens in the order of the story. Pure navigation, changes nothing.
(function () {
  const $ = (id) => document.getElementById(id);
  const STEPS = [
    { view: "observe", title: "1 · Observe", text: "Each node watches its own road. Here a video plays the role of the camera: the model finds every vehicle, follows it, and counts it once when it crosses the line." },
    { view: "network", title: "2 · Share", text: "Nodes send what they see directly to each other. There is no central server. Stop a node and the others carry on." },
    { view: "live", title: "3 · Decide", text: "Together the nodes form a regional picture. When congestion stays high long enough, an alert fires automatically." },
    { view: "proof", title: "4 · Prove", text: "Every state and alert is written to a log that cannot be edited without being noticed. Press Verify now to check it." },
  ];
  let i = -1;

  function go(n) {
    if (n < 0 || n >= STEPS.length) return close();
    i = n;
    const s = STEPS[i];
    location.hash = "#" + s.view;
    $("tour").hidden = false;
    $("tour-step").textContent = "Step " + (i + 1) + " of " + STEPS.length;
    $("tour-title").textContent = s.title;
    $("tour-text").textContent = s.text;
    $("tour-prev").disabled = i === 0;
    $("tour-next").textContent = i === STEPS.length - 1 ? "Finish" : "Next";
    $("tour-next").focus();
  }
  function close() { i = -1; $("tour").hidden = true; $("tour-btn").focus(); }

  $("tour-btn").addEventListener("click", () => go(0));
  $("tour-next").addEventListener("click", () => go(i + 1));
  $("tour-prev").addEventListener("click", () => go(i - 1));
  $("tour-close").addEventListener("click", close);
  document.addEventListener("keydown", (e) => {
    if ($("tour").hidden) return;
    if (e.key === "ArrowRight") go(i + 1);
    else if (e.key === "ArrowLeft") go(i - 1);
    else if (e.key === "Escape") close();
  });
})();
