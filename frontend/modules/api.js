/**
 * Shared browser API adapter.
 *
 * The application deliberately keeps this dependency free so it can be loaded
 * directly by the existing HTML without a build step.
 */

export class ApiRequestError extends Error {
    constructor(message, { status = 0, payload = null, body = '', headers = {}, data = payload } = {}) {
        super(message);
        this.name = 'ApiRequestError';
        this.status = status;
        this.payload = payload;
        this.body = body;
        this.headers = headers;
        this.data = data;
    }
}

export function getApiErrorDetail(payload, body, fallback) {
    const detail = payload?.detail ?? payload?.message ?? payload?.error;
    if (typeof detail === 'string' && detail.trim()) return detail.trim();
    if (Array.isArray(detail)) {
        const messages = detail.map((item) => item?.msg || item?.message || item).filter(Boolean);
        if (messages.length) return messages.join('; ');
    }
    if (detail && typeof detail === 'object') {
        try {
            return JSON.stringify(detail);
        } catch (_) {
            // Fall through to the response text/status fallback.
        }
    }
    if (String(body || '').trim()) return String(body).trim();
    return fallback;
}

export function getResponseHeaders(response) {
    const headers = {};
    if (response?.headers && typeof response.headers.forEach === 'function') {
        response.headers.forEach((value, key) => {
            headers[String(key)] = String(value);
        });
    }
    return headers;
}

/** Fetch and decode one response exactly once. */
export async function requestJson(url, options = {}) {
    const {
        responseType = 'json',
        allowStatuses = [],
        returnMeta = false,
        ...fetchOptions
    } = options || {};
    let response;
    try {
        response = await fetch(url, fetchOptions);
    } catch (error) {
        throw new ApiRequestError(error?.message || 'Network request failed');
    }

    const body = await response.text();
    const responseHeaders = getResponseHeaders(response);
    let payload = null;
    let payloadParsed = false;
    if (body.trim()) {
        try {
            payload = JSON.parse(body);
            payloadParsed = true;
        } catch (_) {
            payload = null;
        }
    }

    if (!response.ok && !allowStatuses.includes(response.status)) {
        throw new ApiRequestError(
            getApiErrorDetail(payload, body, `Request failed (${response.status})`),
            { status: response.status, payload, body, headers: responseHeaders }
        );
    }
    if (response.status === 204 || !body.trim()) {
        const decoded = responseType === 'text' ? null : (payloadParsed ? payload : null);
        return returnMeta
            ? { data: decoded, status: response.status, headers: responseHeaders, payload, body }
            : decoded;
    }
    const decoded = responseType === 'text' ? body : payload;
    if (responseType === 'text' || payloadParsed) {
        return returnMeta
            ? { data: decoded, status: response.status, headers: responseHeaders, payload, body }
            : decoded;
    }
    throw new ApiRequestError(getApiErrorDetail(null, body, 'Backend returned invalid JSON'), {
        status: response.status,
        body,
        headers: responseHeaders
    });
}
