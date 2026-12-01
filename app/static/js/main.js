// Main Application UI Controller — Semantic Token Reader, Charts & Infinite Scroll

window.getCsrfToken = function () {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? (meta.getAttribute('content') || '') : '';
};

// Automatically attach X-CSRFToken to same-origin state-changing fetch() requests
(function installGlobalCsrfFetch() {
    if (typeof window.fetch !== 'function' || window.__csrfFetchInstalled) return;
    window.__csrfFetchInstalled = true;
    const origFetch = window.fetch.bind(window);
    const unsafeMethods = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

    window.fetch = function (input, init = {}) {
        const method = String(
            (init && init.method) || (input && typeof input === 'object' && input.method) || 'GET'
        ).toUpperCase();

        if (unsafeMethods.has(method)) {
            let isSameOrigin = true;
            try {
                const rawUrl = typeof input === 'string' ? input : (input && input.url) || '';
                if (rawUrl) {
                    const resolved = new URL(rawUrl, window.location.origin);
                    isSameOrigin = resolved.origin === window.location.origin;
                }
            } catch (e) {
                isSameOrigin = false;
            }

            if (isSameOrigin) {
                const token = window.getCsrfToken();
                if (token) {
                    const headers = new Headers(init.headers || (input instanceof Request ? input.headers : undefined));
                    if (!headers.has('X-CSRFToken') && !headers.has('X-CSRF-Token')) {
                        headers.set('X-CSRFToken', token);
                    }
                    init = Object.assign({}, init, { headers });
                }
            }
        }
        return origFetch(input, init);
    };
})();

window.getDribbbleTokens = function () {
    const styles = getComputedStyle(document.documentElement);
    const read = (name, fallback) => (styles.getPropertyValue(name) || '').trim() || fallback;
    return {
        textPrimary: read('--color-text-primary', '#0D0C22'),
        textSecondary: read('--color-text-secondary', '#727AC0'),
        textMuted: read('--color-text-muted', '#9890AC'),
        textSubtle: read('--color-text-subtle', '#9E9EA7'),
        textLight: read('--color-text-light', '#BEB9CA'),
        textInverse: read('--color-text-inverse', '#FFFFFF'),
        accent: read('--color-accent', '#EA4C89'),
        surfaceCyan: read('--color-surface-cyan', '#C4F5FE'),
        bgCanvas: read('--color-bg-canvas', '#F3F3F6'),
        bgElevated: read('--color-bg-elevated', '#F8F8FC'),
        borderSubtle: read('--color-border-subtle', '#E7E7E9'),
        borderMuted: read('--color-border-muted', '#ECEBF0'),
    };
};

// Shared request deduplication, polling & background job UI helpers
window.appPerf = (function () {
    const inFlight = new Map();
    const abortControllers = new Map();

    async function guardedFetch(key, url, options = {}) {
        if (options.abortPrevious && abortControllers.has(key)) {
            try {
                abortControllers.get(key).abort();
            } catch (e) { }
        } else if (!options.abortPrevious && inFlight.has(key)) {
            return inFlight.get(key);
        }

        const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
        if (ctrl && !options.signal) {
            options.signal = ctrl.signal;
            abortControllers.set(key, ctrl);
        }

        const p = fetch(url, options).finally(() => {
            if (inFlight.get(key) === p) inFlight.delete(key);
            if (ctrl && abortControllers.get(key) === ctrl) abortControllers.delete(key);
        });
        inFlight.set(key, p);
        return p;
    }

    function createVisibilityPoller(fn, intervalMs = 2000) {
        let timerId = null;
        let stopped = false;
        let running = false;

        async function tick() {
            if (stopped || running || document.hidden) return;
            running = true;
            try {
                const keepGoing = await fn();
                if (keepGoing === false) {
                    stop();
                    return;
                }
            } finally {
                running = false;
                if (!stopped && !document.hidden) {
                    timerId = setTimeout(tick, intervalMs);
                }
            }
        }

        function onVisChange() {
            if (!document.hidden && !stopped && !running) {
                clearTimeout(timerId);
                tick();
            }
        }

        function start(initialDelayMs = 400) {
            document.addEventListener('visibilitychange', onVisChange);
            timerId = setTimeout(tick, initialDelayMs);
        }

        function stop() {
            stopped = true;
            clearTimeout(timerId);
            document.removeEventListener('visibilitychange', onVisChange);
        }

        return { start, stop };
    }

    function initBackgroundJobTracker(opts) {
        if (!opts || !opts.jobId || !opts.statusUrl) return null;
        const bar = opts.barEl;
        const badge = opts.badgeEl;
        const textEl = opts.stageEl;
        const countEl = opts.countEl;
        const card = opts.cardEl;

        const poller = createVisibilityPoller(async () => {
            try {
                const res = await fetch(opts.statusUrl, {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                });
                if (!res.ok) return true;
                const data = await res.json();
                const j = data.job;
                if (!j) return false;

                if (badge) badge.textContent = (j.status || 'RUNNING').toUpperCase();
                if (bar) bar.style.width = (j.percent || 15) + '%';
                if (textEl) textEl.textContent = j.stage_text || 'Processing...';
                if (countEl) {
                    countEl.textContent = `${j.processed_items} / ${j.total_items} (${j.percent}%)`;
                }

                if (j.status === 'completed') {
                    if (bar) {
                        bar.className = 'progress-bar bg-success';
                        bar.style.width = '100%';
                    }
                    if (badge) badge.className = 'badge bg-success';
                    if (typeof opts.onComplete === 'function') {
                        opts.onComplete(j);
                    }
                    return false;
                }
                if (j.status === 'failed') {
                    if (bar) bar.className = 'progress-bar bg-danger';
                    if (badge) badge.className = 'badge bg-danger';
                    if (textEl && j.error_message) textEl.textContent = j.error_message;
                    if (card) card.classList.add('border-danger');
                    return false;
                }
                return true;
            } catch (err) {
                return true;
            }
        }, opts.intervalMs || 1200);

        poller.start(300);
        return poller;
    }

    return { guardedFetch, createVisibilityPoller, initBackgroundJobTracker };
})();

document.addEventListener('DOMContentLoaded', () => {
    const prefersReducedMotion = window.matchMedia &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const tokens = window.getDribbbleTokens();

    // 0. Global double-submit guard on POST forms (prevents duplicate API requests)
    document.addEventListener('submit', (e) => {
        if (e.defaultPrevented) return;
        const form = e.target;
        if (!form || form.dataset.noLock === 'true') return;
        const method = (form.getAttribute('method') || 'GET').toUpperCase();
        if (method !== 'POST') return;

        if (form.dataset.submitting === 'true') {
            e.preventDefault();
            return;
        }
        form.dataset.submitting = 'true';
        const btn = e.submitter || form.querySelector('button[type="submit"]');
        if (btn && !btn.disabled) {
            btn.dataset.origHtml = btn.innerHTML;
            btn.disabled = true;
            if (!btn.dataset.skipSpinner) {
                const label = btn.getAttribute('data-loading-text') || btn.textContent.trim();
                btn.textContent = label ? `${label}...` : 'Working...';
            }
        }
        // Auto-recover after 12s in case submission stays on page (e.g., download or JS-handled)
        setTimeout(() => {
            form.dataset.submitting = 'false';
            if (btn && btn.dataset.origHtml) {
                btn.innerHTML = btn.dataset.origHtml;
                btn.disabled = false;
            }
        }, 12000);
    });

    // 1. Configure Chart.js strictly using named Dribbble design tokens
    if (window.Chart) {
        Chart.defaults.color = tokens.textPrimary;
        Chart.defaults.borderColor = tokens.borderMuted;
        Chart.defaults.font.family = "'Mona Sans', sans-serif";
        Chart.defaults.font.size = 11;
        Chart.defaults.plugins.tooltip.backgroundColor = tokens.textPrimary;
        Chart.defaults.plugins.tooltip.titleColor = tokens.textInverse;
        Chart.defaults.plugins.tooltip.bodyColor = tokens.bgElevated;
        Chart.defaults.plugins.tooltip.borderColor = tokens.textSecondary;
        Chart.defaults.plugins.tooltip.borderWidth = 1;
        Chart.defaults.plugins.tooltip.padding = 10;
        Chart.defaults.plugins.tooltip.cornerRadius = 8;
        Chart.defaults.animation.duration = prefersReducedMotion ? 0 : 300;
    }

    // 2. Dashboard Background Switch (Canvas <-> Elevated Lavender Surface)
    const themeBtn = document.getElementById('themeToggleBtn');
    if (themeBtn) {
        themeBtn.addEventListener('click', () => {
            const currentSurface = document.documentElement.getAttribute('data-surface-mode') || 'default';
            const nextSurface = currentSurface === 'default' ? 'studio' : 'default';
            document.documentElement.setAttribute('data-surface-mode', nextSurface);

            const icon = themeBtn.querySelector('i');
            if (icon) {
                icon.className = nextSurface === 'studio' ? 'bi bi-palette-fill' : 'bi bi-palette';
            }

            window.appPerf.guardedFetch('toggle-theme', '/toggle-theme', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/x-www-form-urlencoded',
                },
                body: new URLSearchParams({ theme: nextSurface === 'studio' ? 'dark' : 'light' })
            }).catch(err => console.debug('Theme sync failed:', err));
        });
    }

    // 3. Mobile Sidebar Drawer + Backdrop
    const toggleBtn = document.getElementById('sidebarToggleBtn');
    const closeBtn = document.getElementById('sidebarCloseBtn');
    const sidebar = document.querySelector('.app-sidebar');
    const backdrop = document.getElementById('sidebarBackdrop');

    function closeMobileSidebar() {
        if (sidebar) sidebar.classList.remove('show');
        if (backdrop) backdrop.classList.remove('show');
    }

    if (toggleBtn && sidebar) {
        toggleBtn.addEventListener('click', () => {
            const willOpen = !sidebar.classList.contains('show');
            sidebar.classList.toggle('show', willOpen);
            if (backdrop) backdrop.classList.toggle('show', willOpen);
        });
    }

    if (closeBtn) closeBtn.addEventListener('click', closeMobileSidebar);
    if (backdrop) backdrop.addEventListener('click', closeMobileSidebar);

    // 4. Gentle Opacity Reveal
    if (!prefersReducedMotion) {
        const revealTargets = document.querySelectorAll('.app-content .card, .auth-layout .card');
        revealTargets.forEach((card, idx) => {
            if (card.closest('#emailsCardList') || card.closest('.kanban-tasks-container')) return;
            const stepDelay = Math.min(idx, 4) * 30;
            card.style.animationDelay = `${stepDelay}ms`;
            card.classList.add('dribbble-reveal');
        });
    }

    // 5. Auto-dismiss alerts cleanly
    const alerts = document.querySelectorAll('.alert-dismissible');
    alerts.forEach(alert => {
        setTimeout(() => {
            const bsAlert = bootstrap.Alert.getOrCreateInstance(alert);
            if (bsAlert) bsAlert.close();
        }, 5000);
    });

    // 6. Top navigation loading progress bar for smooth page feedback
    const loadBar = document.getElementById('pageLoadBar');
    if (loadBar) {
        window.addEventListener('pageshow', () => loadBar.classList.remove('active'));
        document.addEventListener('click', (e) => {
            const link = e.target && e.target.closest ? e.target.closest('a[href]') : null;
            if (!link || link.target === '_blank' || link.hasAttribute('download')) return;
            const href = link.getAttribute('href') || '';
            if (!href || href.startsWith('#') || href.startsWith('javascript:')) return;
            if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
            if (href.startsWith('/')) {
                loadBar.classList.add('active');
                setTimeout(() => loadBar.classList.remove('active'), 8000);
            }
        });
    }
});

// Shared infinite scroll controller for single-page continuous mail lists
window.initInfiniteScroll = function (opts) {
    const sentinel = opts.sentinel;
    const spinner = opts.spinner;
    const loadMoreBtn = opts.loadMoreBtn;
    const errorEl = opts.errorEl;
    const retryBtn = opts.retryBtn;
    const endIndicator = opts.endIndicator;

    let isLoading = false;
    let observer = null;

    function setLoadingUi(loading) {
        if (spinner) {
            spinner.classList.toggle('d-none', !loading);
            spinner.classList.toggle('d-flex', loading);
        }
        if (loadMoreBtn) {
            loadMoreBtn.classList.toggle('d-none', loading || !opts.hasMore());
        }
        if (loading && errorEl) {
            errorEl.classList.add('d-none');
        }
    }

    async function triggerLoad() {
        if (isLoading || !opts.hasMore()) return;
        isLoading = true;
        setLoadingUi(true);
        let added = 0;
        let errored = false;
        try {
            added = await opts.fetchNext();
        } catch (err) {
            errored = true;
            if (errorEl) errorEl.classList.remove('d-none');
        } finally {
            isLoading = false;
            setLoadingUi(false);
            if (!opts.hasMore()) {
                if (endIndicator) endIndicator.classList.remove('d-none');
                if (observer) observer.disconnect();
            } else if (!errored && added > 0 && observer && sentinel) {
                observer.unobserve(sentinel);
                observer.observe(sentinel);
            }
        }
    }

    if (loadMoreBtn) loadMoreBtn.addEventListener('click', triggerLoad);
    if (retryBtn) retryBtn.addEventListener('click', triggerLoad);

    if (sentinel && opts.hasMore()) {
        if ('IntersectionObserver' in window) {
            observer = new IntersectionObserver(
                function (entries) {
                    entries.forEach(entry => {
                        if (entry.isIntersecting && opts.hasMore() && !isLoading) {
                            triggerLoad();
                        }
                    });
                },
                { root: null, rootMargin: '240px 0px', threshold: 0.01 }
            );
            observer.observe(sentinel);
        } else {
            window.addEventListener('scroll', function () {
                if (!opts.hasMore() || isLoading) return;
                if (window.innerHeight + window.scrollY >= document.body.offsetHeight - 250) {
                    triggerLoad();
                }
            }, { passive: true });
        }
    }

    return { triggerLoad };
};
