const FOCUSABLE_SELECTOR = [
    'button:not([disabled])',
    '[href]',
    'input:not([disabled])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])'
].join(',');

const RESTORE_ATTRIBUTES = [
    'id',
    'data-action',
    'data-path',
    'data-video-path',
    'data-subtitle-path',
    'data-language',
    'data-row-index',
    'data-index',
    'data-tab',
    'data-file-id',
    'data-provider',
    'data-modal-action'
];

function isEditableEscapeTarget(target, view) {
    if (!(target instanceof view.Element)) return false;
    const editable = target.closest('input, textarea, select, [contenteditable]');
    if (!editable) return false;
    if (editable instanceof view.HTMLInputElement || editable instanceof view.HTMLTextAreaElement) {
        return !editable.disabled && !editable.readOnly;
    }
    if (editable instanceof view.HTMLSelectElement) return !editable.disabled;
    return editable.getAttribute('contenteditable') !== 'false';
}

function launcherFor(element, view) {
    if (!(element instanceof view.HTMLElement)) return null;
    return element.closest?.('[data-action], [id]') || element;
}

function describeLauncher(element, view) {
    const launcher = launcherFor(element, view);
    if (!launcher) return null;
    const attributes = {};
    RESTORE_ATTRIBUTES.forEach((attribute) => {
        const value = launcher.getAttribute?.(attribute);
        if (value != null && String(value).trim()) attributes[attribute] = String(value);
    });
    // A rerender commonly gives a delegated action a new DOM id. Action plus
    // payload identifies the equivalent launcher more reliably than that id.
    if (attributes['data-action']) delete attributes.id;
    return Object.keys(attributes).length ? attributes : null;
}

function matchesLauncher(element, descriptor) {
    if (!element || !descriptor) return false;
    return Object.entries(descriptor).every(([attribute, expected]) => (
        String(element.getAttribute?.(attribute) || '') === expected
    ));
}

export function createModalManager(view = window, doc = document) {
    const registry = new Map();
    const focusRestoration = new Map();
    let attached = false;

    const visible = () => Array.from(doc.querySelectorAll('.modal-overlay'))
        .filter((modal) => !modal.classList.contains('hidden'));
    const zIndex = (modal) => {
        const inline = Number.parseInt(modal?.style?.zIndex, 10);
        if (Number.isFinite(inline)) return inline;
        const computed = Number.parseInt(view.getComputedStyle(modal).zIndex, 10);
        return Number.isFinite(computed) ? computed : 2000;
    };
    const top = () => visible().reduce((current, modal) => {
        if (!current || zIndex(modal) >= zIndex(current)) return modal;
        return current;
    }, null);
    const isUsable = (element) => (
        element instanceof view.HTMLElement
        && element.isConnected !== false
        && !element.disabled
        && element.offsetParent !== null
    );
    const focusables = (modal) => Array.from(modal?.querySelectorAll(FOCUSABLE_SELECTOR) || [])
        .filter(isUsable);

    const focusInitial = (modal) => {
        if (!modal) return null;
        const initial = modal.querySelector('[data-modal-initial-focus]');
        const target = isUsable(initial) ? initial : focusables(modal)[0];
        if (target) {
            target.focus();
            return target;
        }
        if (!modal.hasAttribute('tabindex')) modal.setAttribute('tabindex', '-1');
        if (typeof modal.focus === 'function') modal.focus();
        return modal;
    };

    const resolveLauncher = (descriptor) => {
        if (!descriptor) return null;
        const candidates = Array.from(doc.querySelectorAll('[data-action], [id]'));
        return candidates.find((element) => matchesLauncher(element, descriptor)) || null;
    };

    const restoreFocus = (modal) => {
        const record = focusRestoration.get(modal.id) || {};
        focusRestoration.delete(modal.id);
        const previous = record.element;
        if (isUsable(previous) && !modal.contains(previous)) {
            previous.focus();
            return previous;
        }
        const equivalent = resolveLauncher(record.descriptor);
        if (isUsable(equivalent) && !modal.contains(equivalent)) {
            equivalent.focus();
            return equivalent;
        }
        const underlying = top();
        if (underlying) return focusInitial(underlying);
        const parent = doc.querySelector('[data-modal-parent-focus]')
            || doc.querySelector('[data-page-focus-target]')
            || doc.querySelector('main')
            || doc.querySelector('[role="main"]');
        if (isUsable(parent)) {
            parent.focus();
            return parent;
        }
        if (doc.body && typeof doc.body.focus === 'function') {
            if (!doc.body.hasAttribute('tabindex')) doc.body.setAttribute('tabindex', '-1');
            doc.body.focus();
            return doc.body;
        }
        return null;
    };

    const closeById = (id) => {
        const modal = doc.getElementById(id);
        if (modal) manager.close(modal);
    };

    const manager = {
        register(id, close) {
            registry.set(String(id || ''), typeof close === 'function' ? close : () => closeById(id));
        },

        open(modal) {
            if (!modal) return;
            const currentlyFocused = doc.activeElement instanceof view.HTMLElement ? doc.activeElement : null;
            if (!modal.classList.contains('hidden')) {
                focusInitial(modal);
                return;
            }
            focusRestoration.set(modal.id, {
                element: currentlyFocused,
                descriptor: describeLauncher(currentlyFocused, view)
            });
            const highest = visible().reduce((max, candidate) => Math.max(max, zIndex(candidate)), 2000);
            modal.style.zIndex = String(highest + 10);
            modal.classList.remove('hidden');
            modal.setAttribute('aria-hidden', 'false');
            modal.setAttribute('aria-modal', 'true');
            doc.body.classList.add('modal-open');
            focusInitial(modal);
        },

        close(modal) {
            if (!modal) return;
            modal.classList.add('hidden');
            modal.setAttribute('aria-hidden', 'true');
            modal.removeAttribute('aria-modal');
            modal.style.removeProperty('z-index');
            if (!visible().length) doc.body.classList.remove('modal-open');
            restoreFocus(modal);
        },

        closeTop() {
            const modal = top();
            if (!modal) return false;
            const callback = registry.get(modal.id);
            if (callback) {
                callback();
                // A feature callback may be unavailable while a modal is
                // being torn down. Never leave the overlay stranded open.
                if (!modal.classList.contains('hidden')) manager.close(modal);
            } else {
                manager.close(modal);
            }
            return true;
        },

        repairFocus() {
            const modal = top();
            if (!modal) return null;
            const active = doc.activeElement;
            if (!modal.contains(active) || !isUsable(active)) return focusInitial(modal);
            return active;
        },

        getTopVisibleOverlay() {
            return top();
        },

        getModalZIndex(modal) {
            return zIndex(modal);
        },

        attach() {
            if (attached) return;
            attached = true;
            doc.addEventListener('focusin', () => {
                manager.repairFocus();
            }, true);
            doc.addEventListener('keydown', (event) => {
                const modal = top();
                if (!modal) return;
                manager.repairFocus();
                if (event.key === 'Escape') {
                    if (event.defaultPrevented || isEditableEscapeTarget(event.target, view)) return;
                    if (manager.closeTop()) event.preventDefault();
                    return;
                }
                if (event.key !== 'Tab') return;
                const items = focusables(modal);
                if (!items.length) return;
                const first = items[0];
                const last = items[items.length - 1];
                if (!items.includes(doc.activeElement)) {
                    event.preventDefault();
                    (event.shiftKey ? last : first).focus();
                    return;
                }
                if (event.shiftKey && doc.activeElement === first) {
                    event.preventDefault();
                    last.focus();
                } else if (!event.shiftKey && doc.activeElement === last) {
                    event.preventDefault();
                    first.focus();
                }
            }, true);
        }
    };
    return manager;
}
