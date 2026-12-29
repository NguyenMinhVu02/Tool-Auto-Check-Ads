export function toolStatus(item) {
  if (!item.installed) return item.required ? 'missing' : 'optional';
  if (item.ai && item.logged_in === false) return 'login';
  return 'ok';
}

export function setupSummary(status) {
  const items = status?.items || [];
  const missingRequired = items.filter((item) => item.required && !item.installed).map((item) => item.id);
  const aiInstalled = items.some((item) => item.ai && item.installed);
  const cliMissing = !items.some((item) => item.ai && !item.key && item.installed);
  const installAll = [...missingRequired, ...(aiInstalled || !items.some((item) => item.id === 'claude') ? [] : ['claude'])];
  return {
    ready: Boolean(status?.ready),
    missingRequired: installAll,
    installAll,
    aiMissing: !aiInstalled,
    cliMissing,
    aiChoices: aiInstalled ? [] : items.filter((item) => item.ai && !item.key && !item.installed).map((item) => item.id),
    needsLoginHint: items.some((item) => item.ai && item.installed && item.logged_in !== true),
  };
}

// Java and JADX need no choice or login, so the setup page installs them by itself.
export function autoInstallTools(status) {
  return (status?.items || []).filter((item) => item.required && !item.installed).map((item) => item.id);
}

// Audits need one AI (a CLI or a Gemini key): say so before the user uploads an APK, not after it fails.
export function aiGate(engines, loading) {
  const ready = (engines || []).some((item) => item.installed);
  return {
    blocked: !loading && !ready,
    message: 'Máy chưa có AI để kiểm tra. Chọn 1 trong 3: dán Gemini API key (không cần cài gì), hoặc cài và đăng nhập Claude CLI hay Codex CLI.',
  };
}
