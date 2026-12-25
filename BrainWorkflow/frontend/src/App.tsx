import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { Activity, ArrowUpRight, CircleAlert, FileText, FlaskConical, GitBranch, Play, Radio, Sprout, Square, Wrench, X } from 'lucide-react';
import { ApplicationClient } from './api';
import type { ApplicationState, Lane, LaneView, ResearchScope, Stage, TrackedCommand } from './types';
import { WorkflowNavigation } from './components/WorkflowNavigation';
import { ExperimentTree } from './components/ExperimentTree';
import { fact, NodeDetail, Status, stateName } from './components/NodeDetail';
import { SeedView } from './components/SeedView';
import { RepairView } from './components/RepairView';
import './styles.css';

const STAGES = [
  { id: 'scout', name: 'Scout', label: '实验树', icon: GitBranch },
  { id: 'seed', name: 'Seed', label: '保留核心', icon: Sprout },
  { id: 'repair', name: 'Repair', label: '修复实验', icon: Wrench },
] as const;
const CONNECTION_NAMES = { connecting: '正在连接', live: '实时连接', reconnecting: '重连中 · 轮询备用', polling: '轮询更新 · 实时连接待恢复', offline: '离线 · 自动重试', fixture: '离线测试 · 非实时数据' };
const TASK_NAMES: Record<string, string> = { accepted: '已创建', preparing: '准备中', planning: '规划中', queued: '排队中', prepared: '已封存 · 待启动', running: '运行中', stopped: '已停止', failed: '已结束 · 失败', stalled: '已结束 · 卡死', awaiting_submission: '待提交', completed_no_candidate: '研究完成' };

// Input: lane (Lane). Output: new local-only LaneView, initialized to an inspectable server stage.
function initialView(lane: Lane): LaneView {
  return { stage: STAGES.some(s => s.id === lane.stage.toLowerCase()) ? lane.stage.toLowerCase() as Stage : 'scout', selected: {}, collapsed: [], scroll: {}, focus: null };
}

// Input: tracked command. Output: human-readable acknowledgment, never implying research/Stop fence completion.
function commandMessage(command: TrackedCommand): string {
  const action = command.action === 'start' ? 'Start' : 'Stop';
  if (command.status === 'pending') return `正在发送 ${action}`;
  if (command.status === 'unknown') return `${action} 回执未确认，正在核对；不会自动重发。`;
  if (['accepted', 'queued', 'running'].includes(command.status)) return `${action} 已受理${command.job_id ? ` · 任务 ${command.job_id}` : ''}${command.action === 'stop' ? ' · 等待持久状态确认' : ''}`;
  return command.message || `${action}：${stateName(command.status)}`;
}

interface ScrollProps {
  name: string;
  view: LaneView;
  onView: (patch: Partial<LaneView>) => void;
  active: boolean;
  children: ReactNode;
  className?: string;
  testId?: string;
}

// Input: local scroll key, LaneView, visibility and children. Output: stable scroll region retaining independent positions.
function ScrollRegion({ name, view, onView, active, children, className = '', testId }: ScrollProps) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => { if (active && ref.current) ref.current.scrollTop = view.scroll[name] ?? 0; }, [active, name]);
  return <div ref={ref} className={`scroll-region ${className}`} data-testid={testId} onScroll={event => {
    onView({ scroll: { ...view.scroll, [name]: event.currentTarget.scrollTop } });
  }}>{children}</div>;
}

// Input: authoritative lane and local-only browsing state. Output: persistent Scout/Seed/Repair views with independent scroll/focus.
function LaneWorkspace({ lane, active, view, onView }: { lane: Lane; active: boolean; view: LaneView; onView: (patch: Partial<LaneView>) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const wasActive = useRef(false);
  useLayoutEffect(() => {
    if (active && !wasActive.current && view.focus) {
      Array.from(ref.current?.querySelectorAll<HTMLElement>('[data-view-focus]') ?? []).find(el => el.dataset.viewFocus === view.focus)?.focus({ preventScroll: true });
    }
    wasActive.current = active;
  }, [active, view.focus]);
  const stageNodes = { scout: lane.nodes, seed: lane.seeds, repair: lane.repair };
  return <div ref={ref} hidden={!active} className="lane-workspace" onFocusCapture={event => {
    const id = (event.target as HTMLElement).dataset.viewFocus;
    if (id && id !== view.focus) onView({ focus: id });
  }}>
    <div className="lane-heading"><div><p className="eyebrow">研究流程</p><h1>{lane.name}</h1></div><div className="execution-stage"><Activity size={15} /><span>当前执行阶段</span><strong>{stateName(lane.stage) || '未知'}</strong><Status value={lane.status} /></div></div>
    <div className="stage-tabs" role="tablist" aria-label={`${lane.name} 阶段浏览`} onKeyDown={event => {
      const index = STAGES.findIndex(s => s.id === view.stage);
      const next = event.key === 'ArrowRight' ? (index + 1) % 3 : event.key === 'ArrowLeft' ? (index + 2) % 3 : event.key === 'Home' ? 0 : event.key === 'End' ? 2 : -1;
      if (next !== -1) { event.preventDefault(); onView({ stage: STAGES[next].id }); ref.current?.querySelector<HTMLButtonElement>(`[data-stage="${STAGES[next].id}"]`)?.focus(); }
    }}>
      {STAGES.map(({ id, name, label, icon: Icon }) => <button key={id} role="tab" id={`${lane.lane_id}-${id}-tab`} aria-controls={`${lane.lane_id}-${id}-panel`} aria-selected={view.stage === id} tabIndex={view.stage === id ? 0 : -1} data-stage={id} data-view-focus={`stage-${id}`} onClick={() => onView({ stage: id })}><Icon size={16} />{name}<span className="tab-description">{label}</span><span className="tab-count">{stageNodes[id].length}</span></button>)}
    </div>
    {STAGES.map(({ id }) => {
      const nodes = stageNodes[id];
      const selected = nodes.find(n => n.node_id === view.selected[id]) ?? nodes[0];
      const visible = active && view.stage === id;
      const select = (nodeId: string): void => onView({ selected: { ...view.selected, [id]: nodeId } });
      return <div key={id} hidden={view.stage !== id} role="tabpanel" id={`${lane.lane_id}-${id}-panel`} aria-labelledby={`${lane.lane_id}-${id}-tab`} className={`stage-panel ${id === 'repair' ? 'repair-panel' : ''}`}>
        {id === 'repair' ? <>
          <div className="panel-title"><h2>修复实验</h2><span className="muted">{nodes.length} 条记录</span></div>
          <ScrollRegion name="repair-table" view={view} onView={onView} active={visible} className="repair-scroll" testId="repair-scroll"><RepairView nodes={nodes} selected={selected?.node_id} onSelect={select} /></ScrollRegion>
          <ScrollRegion name={`repair-detail-${selected?.node_id ?? ''}`} view={view} onView={onView} active={visible} className="repair-detail"><NodeDetail node={selected} /></ScrollRegion>
        </> : <div className="split-pane">
          <ScrollRegion name={`${id}-list`} view={view} onView={onView} active={visible} className="list-pane">
            {id === 'scout' ? <><div className="panel-title"><h2>预规划实验树</h2><span className="muted">{nodes.length} 个节点</span></div><ExperimentTree nodes={nodes} selected={selected?.node_id} collapsed={view.collapsed} onSelect={select} onToggle={nodeId => onView({ collapsed: view.collapsed.includes(nodeId) ? view.collapsed.filter(v => v !== nodeId) : [...view.collapsed, nodeId] })} /></> : <SeedView nodes={nodes} selected={selected?.node_id} onSelect={select} />}
          </ScrollRegion>
          <ScrollRegion name={`${id}-detail-${selected?.node_id ?? ''}`} view={view} onView={onView} active={visible} className="detail-pane" testId={id === 'scout' ? 'node-detail-scroll' : 'seed-detail-scroll'}><NodeDetail node={selected} /></ScrollRegion>
        </div>}
      </div>;
    })}
  </div>;
}

// Input: injected ApplicationClient (production API or explicit test fixture). Output: Chinese read-only research workspace and group Start/Stop.
export function App({ client }: { client: ApplicationClient }) {
  const state: ApplicationState = useSyncExternalStore(client.subscribe, client.getState, client.getState);
  const { snapshot, connection, error, commands } = state;
  const [selectedLane, setSelectedLane] = useState<string | null>(null);
  const [selectedOption, setSelectedOption] = useState('');
  const [scopeChoice, setScopeChoice] = useState({ key: '', region: '', delay: '', universe: '' });
  const [views, setViews] = useState<Record<string, LaneView>>({});
  const [report, setReport] = useState<{ title: string; body: string } | null>(null);
  const reportDialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { if (report) reportDialog.current?.showModal?.(); else reportDialog.current?.close?.(); }, [report]);
  // Input: selected task ID. Output: Promise<void>; read its existing Markdown, never run knowledge summary.
  const openReport = async (taskId: string): Promise<void> => {
    setReport({ title: taskId, body: '正在读取报告…' });
    try {
      const response = await fetch(`/api/application/report?task_id=${encodeURIComponent(taskId)}`, { credentials: 'same-origin', cache: 'no-store' });
      const result = await response.json();
      setReport(current => current?.title === taskId ? { title: taskId, body: response.ok ? result.body : result.error } : current);
    } catch { setReport(current => current?.title === taskId ? { title: taskId, body: '报告读取失败；研究任务状态未改变。' } : current); }
  };
  useEffect(() => { client.start(); return () => client.dispose(); }, [client]);
  const optionId = snapshot?.options.some(o => o.option_id === selectedOption && o.startable !== false) ? selectedOption : snapshot?.options.find(o => o.startable !== false)?.option_id ?? '';
  const option = snapshot?.options.find(o => o.option_id === optionId);
  const newResearch = snapshot?.start_mode ? snapshot.start_mode === 'new' :
    !snapshot || snapshot.group.group_id === 'none' || snapshot.group.status === 'retired';
  const manualScope = newResearch && option?.selection_mode === 'manual_multiplier';
  const scopeKey = JSON.stringify([manualScope, optionId, option?.scope_selection]);
  useEffect(() => { setScopeChoice({ key: scopeKey, region: '', delay: '', universe: '' }); }, [scopeKey]);
  const choice = scopeChoice.key === scopeKey ? scopeChoice : { key: scopeKey, region: '', delay: '', universe: '' };
  const catalog = option?.scope_selection;
  const choices = catalog?.choices ?? [];
  const regions = [...new Set(choices.map(c => c.region))];
  const delays = [...new Set(choices.filter(c => c.region === choice.region).map(c => c.delay))];
  const pair = choices.filter(c => c.region === choice.region && choice.delay !== '' && c.delay === Number(choice.delay));
  const universes = [...new Set(pair.map(c => c.universe))];
  const configured = catalog?.configured_scope;
  const savedUniverse = configured?.region === choice.region && universes.includes(configured.universe) ? configured.universe : '';
  const universe = savedUniverse || choice.universe;
  const selectedScope: ResearchScope | undefined = choice.region && choice.delay !== '' && universes.includes(universe) ?
    { region: choice.region, delay: Number(choice.delay), universe } : undefined;
  const currentLane = snapshot?.lanes.some(l => l.lane_id === selectedLane) ? selectedLane : null;
  const relevantCommands = commands.filter(c => snapshot?.task_mode === 1 ?
    (c.task_id && c.task_id === snapshot.selected_task_id) || c.status === 'pending' : c.group_id === snapshot?.group.group_id);
  const unresolved = relevantCommands.filter(c => ['pending', 'unknown'].includes(c.status));
  const actionBlocked = (action: 'start' | 'stop'): boolean => snapshot?.task_mode === 1 ? commands.some(c => c.status === 'pending' &&
    (action === 'start' || (c.action === 'stop' && c.task_id === snapshot.selected_task_id))) : relevantCommands.some(c =>
    (action === 'start' || c.action === 'stop') && (['pending', 'unknown'].includes(c.status) ||
      (['accepted', 'queued', 'running'].includes(c.status) && c.expected_revision === snapshot?.request_revision)));
  const latest = relevantCommands.at(-1);
  const feedback = [...unresolved, ...(latest && !unresolved.includes(latest) ? [latest] : [])];
  return <div className="application-shell">
    <header className="application-header"><div className="brand"><FlaskConical size={21} /><span>BrainWorkflow</span><span className="brand-divider">/</span><span className="workspace-label">研究工作台</span></div>
      <div className="group-actions"><label className="sr-only" htmlFor="objective">研究目标</label><select id="objective" value={optionId} disabled={!snapshot || !snapshot.allowed_actions.start || actionBlocked('start')} onChange={event => setSelectedOption(event.target.value)}>
        {!snapshot?.options.length && <option value="">暂无可选目标</option>}{snapshot?.options.map(o => <option key={o.option_id} value={o.option_id} disabled={o.startable === false} title={o.reason}>{o.title}{o.startable === false ? ' · 需独立维护' : ''}</option>)}
      </select><button className="start-button" disabled={!snapshot?.allowed_actions.start || (newResearch && (!optionId || option?.startable === false)) || (manualScope && !selectedScope) || actionBlocked('start') || !['live', 'polling'].includes(connection) || connection === 'fixture'} onClick={() => { if (manualScope) void client.command('start', optionId, selectedScope); else void client.command('start', newResearch ? optionId : undefined); }}><Play size={15} fill="currentColor" />Start</button>
        <button className="stop-button" disabled={!snapshot?.allowed_actions.stop || actionBlocked('stop') || connection === 'fixture'} onClick={() => { void client.command('stop'); }}><Square size={14} fill="currentColor" />Stop</button></div>
    </header>
    {snapshot?.task_mode === 1 && <section className="task-list" aria-label="研究任务">
      <div className="task-list-heading"><h2>研究任务</h2><span className="muted">{snapshot.tasks?.length ?? 0}</span></div>
      {!snapshot.tasks?.length && <p className="muted">尚无研究任务</p>}
      <div className="task-list-scroll">{snapshot.tasks?.map(task => <div className="task-row" key={task.task_id}>
        <button className="task-select" aria-pressed={task.task_id === snapshot.selected_task_id} onClick={() => client.selectTask(task.task_id)}>
          <span className="task-name">{task.task_id}</span><span className={`task-status task-${task.status}`}>{TASK_NAMES[task.status] ?? task.status}</span>
          {task.reason && <span className="task-reason">{task.reason}</span>}
          {task.report_error && <span className="task-reason">报告保存失败：{task.report_error}</span>}
        </button>
        {task.report_path && <button className="task-report" title="查看研究报告" aria-label={`查看 ${task.task_id} 的研究报告`} onClick={() => { void openReport(task.task_id); }}><FileText size={17} /></button>}
      </div>)}</div>
    </section>}
    <dialog className="report-dialog" ref={reportDialog} onCancel={() => setReport(null)}>
      <header><h2>{report?.title}</h2><button aria-label="关闭报告" title="关闭报告" onClick={() => setReport(null)}><X size={18} /></button></header>
      <pre tabIndex={0}>{report?.body}</pre>
    </dialog>
    {manualScope && <div className="evidence-bar scope-selection">
      <label>Region<select aria-label="Region" value={choice.region} disabled={actionBlocked('start') || !snapshot?.allowed_actions.start} onChange={event => setScopeChoice({ key: scopeKey, region: event.target.value, delay: '', universe: '' })}>
        <option value="">请选择 Region</option>{regions.map(region => <option key={region} value={region}>{region}</option>)}
      </select></label>
      <label>Delay<select aria-label="Delay" value={choice.delay} disabled={!choice.region || actionBlocked('start') || !snapshot?.allowed_actions.start} onChange={event => setScopeChoice({ ...choice, delay: event.target.value, universe: '' })}>
        <option value="">请选择 Delay</option>{delays.map(delay => <option key={delay} value={delay}>D{delay}</option>)}
      </select></label>
      {savedUniverse ? <label>Universe<output aria-label="Universe">{savedUniverse} · 已保存配置</output></label> :
        <label>Universe<select aria-label="Universe" value={choice.universe} disabled={!pair.length || actionBlocked('start') || !snapshot?.allowed_actions.start} onChange={event => setScopeChoice({ ...choice, universe: event.target.value })}>
          <option value="">请选择 Universe</option>{universes.map(u => <option key={u} value={u}>{u}</option>)}
        </select></label>}
      <span>倍率条件由你判断，系统按所选范围研究</span>
      {catalog?.stale && <span>范围目录已过期</span>}
    </div>}
    {snapshot?.preparation && <div className="evidence-bar" role="status">
      <span>范围准备 · {({ checking_fields: '检查本地字段', captured: '采集完成', publish_scope: '保存范围记录', publish_capture: '登记采集来源', failed: '准备失败', cancelled: '已停止', capture: '采集字段', compile: '编译资源', planning: '规划研究', ready: '准备就绪', preflight: '检查资源' } as Record<string, string>)[snapshot.preparation.stage] ?? snapshot.preparation.stage} · {stateName(snapshot.preparation.status)}</span>
      {snapshot.preparation.request_limit !== undefined && snapshot.preparation.request_limit > 0 && <span>请求 {snapshot.preparation.requests_used} / {snapshot.preparation.request_limit}</span>}
      {snapshot.preparation.tool_progress && <>
        <span>{({ retrieving: '检索', validating: '验证', planning: '规划' } as Record<string, string>)[snapshot.preparation.tool_progress.stage]} · {snapshot.preparation.tool_progress.operation}</span>
        <span>查询 {snapshot.preparation.tool_progress.queries} / {snapshot.preparation.tool_progress.max_queries} · 验证 {snapshot.preparation.tool_progress.validations} / {snapshot.preparation.tool_progress.max_validations} · 字节 {snapshot.preparation.tool_progress.returned_bytes} / {snapshot.preparation.tool_progress.max_returned_bytes}</span>
        <time dateTime={snapshot.preparation.tool_progress.activity_at}>{snapshot.preparation.tool_progress.activity_at}</time>
      </>}
      {snapshot.preparation.field_count !== undefined && <span>字段 {snapshot.preparation.field_count}</span>}
      {snapshot.preparation.scope && <span>{snapshot.preparation.scope.region} D{snapshot.preparation.scope.delay} {snapshot.preparation.scope.universe}</span>}
      {snapshot.preparation.reason && <span>{snapshot.preparation.reason}</span>}
    </div>}
    {newResearch && option?.scope && <div className="evidence-bar" role="status">研究范围：{option.scope.region} D{option.scope.delay} {option.scope.universe}{option.scope_source === 'configuration' ? ' · 已保存配置' : ' · 选项绑定'}</div>}
    {newResearch && snapshot?.options.some(o => o.startable === false) && <div className="evidence-bar">{snapshot.options.filter(o => o.startable === false).map(o => <span key={o.option_id}>{o.title}：{o.reason}{o.maintenance_status && o.maintenance_status !== 'not_requested' ? ` · 维护通知 ${o.maintenance_status}` : ''}</span>)}</div>}
    <div className="evidence-bar"><div className="group-state">组状态 {snapshot ? <Status value={snapshot.group.status} /> : <span>未知</span>}{snapshot && <span className="desired-state">期望：{stateName(snapshot.group.desired_state)}</span>}</div>
      {snapshot?.group.daily_budget !== undefined && <span className="budget">共享日预算 <span className="mono">{typeof snapshot.group.daily_budget === 'object' && snapshot.group.daily_budget && !Array.isArray(snapshot.group.daily_budget) && 'used' in snapshot.group.daily_budget && 'limit' in snapshot.group.daily_budget ? `${fact(snapshot.group.daily_budget.used)} / ${fact(snapshot.group.daily_budget.limit)}` : fact(snapshot.group.daily_budget)}</span></span>}
      <span className="connection" data-connection={connection}><Radio size={14} />{CONNECTION_NAMES[connection]}</span>
      <span className="evidence-time">证据 {snapshot?.evidence_at ? <time dateTime={snapshot.evidence_at}>{snapshot.evidence_at}</time> : '未知'}</span>
    </div>
    {(error || snapshot?.blocker || feedback.length > 0) && <div className="feedback-band">
      {error && <div className="notice" role="status"><CircleAlert size={16} />{error}</div>}
      {snapshot?.blocker && <div className="notice blocker" role="alert"><CircleAlert size={16} /><span>{snapshot.blocker}</span></div>}
      {feedback.map(c => <div key={c.command_id} className={`notice command-notice ${['refused', 'rejected', 'failed', 'error', 'conflict'].includes(c.status) ? 'command-error' : ''}`} role={['refused', 'rejected', 'failed', 'error', 'conflict'].includes(c.status) ? 'alert' : 'status'}><span>{commandMessage(c)}</span><span className="command-identity mono" title="命令身份">{c.command_id}</span>{c.message && c.status !== 'unknown' && commandMessage(c) !== c.message && <span>{c.message}</span>}</div>)}
    </div>}
    <WorkflowNavigation lanes={snapshot?.lanes ?? []} selected={currentLane} onSelect={setSelectedLane} />
    <main className="workspace-main">
      {!snapshot ? <div className="initial-state"><FlaskConical size={30} /><h1>研究工作台</h1><p>{connection === 'offline' ? '无法连接本地服务，正在自动重试。' : '正在读取研究状态…'}</p></div> : <>
        <section hidden={currentLane !== null} className="overview"><div className="overview-heading"><p className="eyebrow">研究组</p><h1>流程总览</h1><p className="group-id mono">{snapshot.group.group_id}</p></div>
          {!snapshot.lanes.length ? <div className="empty">暂无研究流程</div> : <div className="overview-table-wrap"><table className="overview-table"><thead><tr><th>研究流程</th><th>状态</th><th>当前阶段</th><th>Scout 节点</th><th>保留核心</th><th>Repair 记录</th><th><span className="sr-only">查看</span></th></tr></thead><tbody>{snapshot.lanes.map(lane => <tr key={lane.lane_id}>
            <td><button className="row-link" aria-label={`查看${lane.name}`} onClick={() => setSelectedLane(lane.lane_id)}>{lane.name}</button><span className="small-id mono">{lane.lane_id}</span></td><td><Status value={lane.status} /></td><td>{lane.stage || '未知'}</td><td className="numeric">{lane.nodes.length}</td><td className="numeric">{lane.seeds.length}</td><td className="numeric">{lane.repair.length}</td><td><button className="icon-button" title={`打开${lane.name}`} aria-label={`打开${lane.name}`} onClick={() => setSelectedLane(lane.lane_id)}><ArrowUpRight size={17} /></button></td>
          </tr>)}</tbody></table></div>}
        </section>
        {snapshot.lanes.map(lane => <LaneWorkspace key={lane.lane_id} lane={lane} active={currentLane === lane.lane_id} view={views[lane.lane_id] ?? initialView(lane)} onView={patch => setViews(previous => ({ ...previous, [lane.lane_id]: { ...(previous[lane.lane_id] ?? initialView(lane)), ...patch } }))} />)}
      </>}
    </main>
    <footer className="application-footer"><span>{snapshot ? `schema v${snapshot.schema_version} · ${snapshot.server_epoch} · #${snapshot.sequence}` : '等待服务快照'}</span><span>最终 Alpha 提交需单独授权</span></footer>
  </div>;
}
