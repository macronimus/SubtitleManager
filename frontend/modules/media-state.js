/** State owned by the media feature, independent of rendering. */

function normalizePath(value) {
    return String(value || '').trim().replace(/\\/g, '/').toLowerCase();
}

export function createMediaFeatureState() {
    let nextPendingId = 0;
    let requestSequence = 0;
    const pending = new Map();
    const pendingCounts = new Map();

    const increment = (key) => pendingCounts.set(key, (pendingCounts.get(key) || 0) + 1);
    const decrement = (key) => {
        const next = (pendingCounts.get(key) || 0) - 1;
        if (next > 0) pendingCounts.set(key, next);
        else pendingCounts.delete(key);
    };

    function beginPending(path, operation = 'update') {
        const mediaPath = String(path || '').trim();
        const key = normalizePath(mediaPath);
        const token = {
            id: `media-pending-${++nextPendingId}`,
            key,
            mediaPath,
            operation: String(operation || 'update')
        };
        pending.set(token.id, token);
        if (key) increment(key);
        return token;
    }

    function completePending(token) {
        if (!token || !pending.has(token.id)) return false;
        pending.delete(token.id);
        if (token.key) decrement(token.key);
        return true;
    }

    const beginPendingBatch = (entries, operation = 'update') => (Array.isArray(entries) ? entries : [])
        .map((entry) => {
            const isDescriptor = entry && typeof entry === 'object' && !Array.isArray(entry);
            return beginPending(
                isDescriptor ? entry.path : entry,
                isDescriptor && entry.operation != null ? entry.operation : operation
            );
        });

    const completePendingBatch = (tokens) => (Array.isArray(tokens) ? tokens : [])
        .reduce((completed, token) => completed + (completePending(token) ? 1 : 0), 0);

    return {
        beginPending,
        completePending,
        beginPendingBatch,
        completePendingBatch,

        isPending(path) {
            const key = normalizePath(path);
            return !!key && (pendingCounts.get(key) || 0) > 0;
        },

        pendingCount(path) {
            return pendingCounts.get(normalizePath(path)) || 0;
        },

        pendingOperations(path) {
            const key = normalizePath(path);
            return Array.from(pending.values())
                .filter((token) => token.key === key)
                .map((token) => token.operation);
        },

        nextMediaRequestSequence() {
            requestSequence += 1;
            return requestSequence;
        },

        isCurrentMediaRequest(sequence) {
            return sequence === requestSequence;
        }
    };
}

/** Coordinate one render for a multi-item state transition at each boundary. */
export function createPendingBatchController(state, onChange = () => {}) {
    if (!state) throw new TypeError('A media feature state is required');
    const notify = (tokens) => onChange(Array.isArray(tokens) ? tokens : []);
    return {
        begin(entries, operation = 'update') {
            const tokens = state.beginPendingBatch(entries, operation);
            notify(tokens);
            return tokens;
        },
        complete(tokens) {
            const values = Array.isArray(tokens) ? tokens : [];
            const completed = state.completePendingBatch(values);
            notify(values);
            return completed;
        }
    };
}
