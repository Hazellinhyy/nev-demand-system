import { $ } from "./dom.js";
import { redrawCachedCharts } from "./chart.js";

let shellInitialized = false;

export function initShellNavigation() {
  if (shellInitialized) return;
  shellInitialized = true;

  const shell = $("appShell");
  const collapseBtn = $("sidebarCollapseBtn");
  const mobileBtn = $("mobileNavToggle");
  const backdrop = $("sidebarBackdrop");

  if (localStorage.getItem("nev_sidebar_collapsed") === "1" && shell) {
    shell.classList.add("sidebar-collapsed");
    if (collapseBtn) collapseBtn.textContent = "⇥";
  }

  if (collapseBtn && shell) {
    collapseBtn.addEventListener("click", () => {
      const collapsed = shell.classList.toggle("sidebar-collapsed");
      collapseBtn.textContent = collapsed ? "⇥" : "⇤";
      localStorage.setItem("nev_sidebar_collapsed", collapsed ? "1" : "0");
      setTimeout(redrawCachedCharts, 220);
    });
  }

  if (mobileBtn && shell) {
    mobileBtn.addEventListener("click", () => {
      shell.classList.toggle("mobile-nav-open");
    });
  }

  if (backdrop && shell) {
    backdrop.addEventListener("click", () => {
      shell.classList.remove("mobile-nav-open");
    });
  }

  document.querySelectorAll(".sidebar .nav").forEach((link) => {
    link.addEventListener("click", () => {
      document
        .querySelectorAll(".sidebar .nav")
        .forEach((n) => n.classList.remove("active"));
      link.classList.add("active");
      if ($("breadcrumbCurrent") && link.dataset.sectionTitle) {
        $("breadcrumbCurrent").textContent = link.dataset.sectionTitle;
      }
      if (shell) {
        shell.classList.remove("mobile-nav-open");
      }
    });
  });

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(redrawCachedCharts, 120);
  });
}
