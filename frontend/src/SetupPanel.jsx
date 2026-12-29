import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, Card, List, Space, Tag, Typography } from 'antd';
import { autoInstallTools, setupSummary, toolStatus } from './setupStatus';

const { Text, Paragraph } = Typography;
const aiNames = { claude: 'Claude CLI', codex: 'Codex CLI' };
let autoInstallTried = false; // once per page load: a failed download must not loop
const statusTags = {
  ok: ['success', 'Đã có'],
  login: ['warning', 'Cần đăng nhập'],
  missing: ['error', 'Chưa có'],
  optional: ['default', 'Chưa cài (tùy chọn)'],
};

async function readJson(response) {
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `Lỗi ${response.status}`);
  return data;
}

export default function SetupPanel({ onReadyChange }) {
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [job, setJob] = useState(null);
  const [queue, setQueue] = useState([]);
  const [guide, setGuide] = useState(null);
  const timerRef = useRef(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const data = await readJson(await fetch('/api/setup/status'));
      setStatus(data);
      onReadyChange?.(data);
    } catch (cause) {
      setError(cause.message);
    } finally {
      setLoading(false);
    }
  }, [onReadyChange]);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => () => clearTimeout(timerRef.current), []);

  const poll = useCallback((id) => {
    timerRef.current = setTimeout(async () => {
      try {
        const data = await readJson(await fetch(`/api/setup/jobs/${id}`));
        setJob(data);
        if (data.state === 'running') poll(id);
        else refresh();
      } catch (cause) {
        setError(cause.message);
      }
    }, 1000);
  }, [refresh]);

  const install = useCallback(async (tool) => {
    setError('');
    // Mark it running before the request: otherwise the queue starts the next tool too early and the server rejects it.
    setJob({ tool, state: 'running', log: [] });
    try {
      const { id } = await readJson(await fetch(`/api/setup/install/${tool}`, { method: 'POST' }));
      setJob({ id, tool, state: 'running', log: [] });
      poll(id);
    } catch (cause) {
      setQueue([]);
      setJob(null);
      setError(cause.message);
    }
  }, [poll]);

  // "Cài tất cả": install the queued tools one after another.
  useEffect(() => {
    if (!queue.length || job?.state === 'running') return;
    if (job?.state === 'error') { setQueue([]); return; }
    const [next, ...rest] = queue;
    setQueue(rest);
    install(next);
  }, [queue, job, install]);

  useEffect(() => {
    const tools = autoInstallTools(status);
    if (autoInstallTried || !tools.length) return;
    autoInstallTried = true;
    setQueue(tools);
  }, [status]);

  const login = async (tool) => {
    setError('');
    try {
      await readJson(await fetch(`/api/setup/login/${tool}`, { method: 'POST' }));
    } catch (cause) {
      setError(cause.message);
    }
  };

  const installGuide = async () => {
    setGuide(null);
    try {
      const { paths } = await readJson(await fetch('/api/setup/reading-guide', { method: 'POST' }));
      setGuide({ type: 'success', message: 'Đã bật. Mở phiên Claude/Codex mới rồi gửi đường dẫn file APK kèm câu hỏi.', description: paths.join(', ') });
    } catch (cause) {
      setGuide({ type: 'error', message: cause.message });
    }
  };

  const summary = setupSummary(status);
  const running = job?.state === 'running' || queue.length > 0;

  return (
    <Card className="setup-card" id="setup" title="Thiết lập máy" extra={<Space>
      <Tag color={summary.ready ? 'success' : 'warning'}>{summary.ready ? 'Sẵn sàng' : 'Còn thiếu công cụ'}</Tag>
      <Button onClick={refresh} loading={loading} disabled={running}>Kiểm tra lại</Button>
    </Space>}>
      <Paragraph type="secondary">Tool cần Java, JADX và ít nhất một AI CLI (Claude hoặc Codex). Java và JADX còn thiếu sẽ tự cài; AI CLI thì bấm Cài rồi đăng nhập. Không cần quyền quản trị. Công cụ được lưu tại <Text code>{status?.tools_dir || '...'}</Text>.</Paragraph>
      {summary.missingRequired.length > 0 && <Button type="primary" disabled={running} onClick={() => setQueue(summary.installAll)} style={{ marginBottom: 12 }}>Cài tất cả phần bắt buộc</Button>}
      {status && summary.aiMissing && <Alert type="error" showIcon style={{ marginBottom: 12 }}
        message="Máy chưa có AI: cần cài ít nhất 1 loại trước khi kiểm tra"
        description="Chọn Claude CLI hoặc Codex CLI, bấm Cài, rồi bấm Đăng nhập. Chỉ cần 1 loại là đủ."
        action={<Space direction="vertical">{summary.aiChoices.map((tool) => <Button key={tool} size="small" type={tool === 'claude' ? 'primary' : 'default'}
          disabled={running} loading={job?.state === 'running' && job.tool === tool} onClick={() => install(tool)}>Cài {aiNames[tool] || tool}</Button>)}</Space>} />}
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <List dataSource={status?.items || []} loading={loading && !status} renderItem={(item) => {
        const state = toolStatus(item);
        const [color, label] = statusTags[state];
        const busyHere = job?.state === 'running' && job.tool === item.id;
        return <List.Item actions={[
          ...(!item.installed ? [<Button key="install" type={item.required ? 'primary' : 'default'} loading={busyHere} disabled={running && !busyHere} onClick={() => install(item.id)}>Cài</Button>] : []),
          ...(item.ai && item.installed ? [<Button key="login" disabled={running} onClick={() => login(item.id)}>{item.logged_in ? 'Đăng nhập lại' : 'Đăng nhập'}</Button>] : []),
        ]}>
          <List.Item.Meta title={<Space wrap><Text strong>{item.label}</Text><Tag color={color}>{label}</Tag>{item.required && <Tag>Bắt buộc</Tag>}{item.ai && <Tag color={summary.aiMissing ? 'error' : 'default'}>Cần ít nhất 1 AI</Tag>}</Space>}
            description={<Space direction="vertical" size={0}>
              <Text type="secondary">{item.purpose}</Text>
              {item.version && <Text type="secondary">Phiên bản: {item.version}</Text>}
              {item.note && <Text type="warning">{item.note}</Text>}
              {item.ai && item.installed && item.logged_in === null && <Text type="secondary">Chưa xác định được trạng thái đăng nhập. Nếu chưa đăng nhập, bấm Đăng nhập.</Text>}
            </Space>} />
        </List.Item>;
      }} />
      {job && <div className="setup-log">
        <Text strong>{job.state === 'running' ? `Đang cài ${job.tool}...` : job.state === 'done' ? `Đã cài xong ${job.tool}` : `Cài ${job.tool} thất bại`}</Text>
        <pre>{(job.log || []).slice(-30).join('\n')}</pre>
        {job.state === 'error' && <Alert type="error" showIcon message={job.error} description="Kiểm tra kết nối mạng rồi bấm Cài lại. Nếu vẫn lỗi, gửi đoạn log trên cho dev." />}
      </div>}
      {summary.needsLoginHint && <Alert type="info" showIcon message="Sau khi bấm Đăng nhập, làm theo hướng dẫn trong cửa sổ vừa mở (trình duyệt sẽ hỏi xác nhận tài khoản). Xong thì quay lại đây bấm Kiểm tra lại." />}
      <div className="setup-guide">
        <Text strong>Đọc APK bằng Claude/Codex (tùy chọn)</Text>
        <Paragraph type="secondary">Thêm hướng dẫn vào Claude/Codex trên máy này để hỏi về code của một APK, không cần mở jadx-gui hay cài MCP. Việc kiểm tra ads không cần bước này.</Paragraph>
        <Button onClick={installGuide} disabled={!status || summary.aiMissing}>Bật đọc APK bằng AI</Button>
        {guide && <Alert showIcon {...guide} style={{ marginTop: 12 }} />}
      </div>
    </Card>
  );
}
