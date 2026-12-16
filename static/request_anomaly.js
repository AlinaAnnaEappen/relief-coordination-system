/**
 * Isolated helper for detecting non-blocking QRF anomaly prompts returned in
 * POST /requests 422 `errors` payloads.
 *
 * NOTE: Parsing human-readable error strings is fragile if backend wording
 * changes; ideally POST /requests should also emit a machine-readable field.
 */
(function (global) {
  function detectAnomalyPrompt(errors) {
    if (!Array.isArray(errors) || errors.length === 0) {
      return { isAnomalyPrompt: false, messages: [] };
    }
    var anomalyMessages = errors.filter(function (msg) {
      return typeof msg === "string" && msg.toLowerCase().indexOf("outside the expected daily range") !== -1;
    });
    return {
      isAnomalyPrompt: anomalyMessages.length > 0 && anomalyMessages.length === errors.length,
      messages: anomalyMessages
    };
  }

  global.detectAnomalyPrompt = detectAnomalyPrompt;
})(window);
