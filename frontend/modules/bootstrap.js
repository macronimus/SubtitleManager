import { ApiRequestError, getApiErrorDetail, getResponseHeaders, requestJson } from './api.js';
import { createModalManager } from './modal.js';
import { createLogFeatureState } from './logs.js';
import { createMediaFeatureState, createPendingBatchController } from './media-state.js';
import { initStudioIcons, mountStudioSettings } from './studio.js?v=studio-6';
import { createProviderTestRunCoordinator, createSettingsFeatureState } from './settings.js?v=studio-6';
import {
    buildVerificationCompatibilityHint,
    createRequestSequenceGuard,
    createVerificationPlayerState,
    bindTimingControls,
    mountMediaDetailsMarkup,
    updateMountedVerificationPlayerSection
} from './verification-player.js?v=studio-6';

// Expose stable, read-only seams for the classic application script. Keeping
// the bootstrap tiny lets the existing no-build HTML remain the integration
// point for the frontend.
window.subtitleManagerApi = Object.freeze({
    ApiRequestError,
    getApiErrorDetail,
    getResponseHeaders,
    requestJson
});

window.subtitleManagerFeatureFactories = Object.freeze({
    mountStudioSettings,
    createLogFeatureState,
    createMediaFeatureState,
    createPendingBatchController,
    createProviderTestRunCoordinator,
    createSettingsFeatureState,
    buildVerificationCompatibilityHint,
    createRequestSequenceGuard,
    createVerificationPlayerState,
    bindTimingControls,
    mountMediaDetailsMarkup,
    updateMountedVerificationPlayerSection
});

initStudioIcons();

const manager = createModalManager(window, document);
window.subtitleManagerModalManager = manager;
[
    ['confirm-modal', () => window.closeConfirmModal?.(false)],
    ['provider-test-modal', () => window.closeProviderTestModal?.()],
    ['manual-conflict-modal', () => window.closeManualConflictModal?.()],
    ['subtitle-language-modal', () => window.closeSubtitleLanguageModal?.()],
    ['inventory-details-modal', () => window.closeDownloadedInventoryDetails?.()],
    ['ignore-viewer-panel', () => window.closeIgnoreViewer?.()],
    ['downloaded-inventory-repair-modal', () => window.closeDownloadedInventoryRepair?.()],
    ['media-details-modal', () => window.closeMediaDetailsModal?.()],
    ['path-browser-modal', () => window.closePathBrowser?.()],
    ['log-history-modal', () => window.closeLogHistoryModal?.()]
].forEach(([id, close]) => manager.register(id, close));
manager.attach();
