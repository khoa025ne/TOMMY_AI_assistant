import { useMemo, useState, type ReactNode } from "react";
import { filterTraces, getLabView, type LabAccess, type LabDiagnostics, type TraceFilter } from "./diagnostics";
import "./lab.css";

const unknown = "Chưa đo";
const dateTime = new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short", timeZone: "Asia/Ho_Chi_Minh" });
const count = new Intl.NumberFormat("vi-VN");

const stageLabels = {
  context: "Xác minh ngữ cảnh", router: "Chọn luồng", retrieval: "Truy xuất tri thức", model: "Mô hình",
  tool: "Công cụ", validator: "Xác thực kết quả", budget: "Ngân sách", turn: "Kết thúc lượt",
};
const stageStatus = {
  ok: "Hoàn tất", partial: "Một phần", denied: "Bị từ chối", unavailable: "Không khả dụng", error: "Lỗi", cancelled: "Đã hủy",
};
const knowledgeStatus = { ready: "Sẵn sàng", stale: "Cần cập nhật", unavailable: "Không khả dụng" };
const evaluationTypes = {
  offline_contract: "Kiểm thử hợp đồng offline",
  live_model: "Đánh giá mô hình thật",
  live_integration: "Đánh giá tích hợp thật",
};

function showCount(value?: number | null) {
  return value == null ? unknown : count.format(value);
}

function showMoney(value?: string | null) {
  return value == null ? unknown : `${value.replace(".", ",")} ₫`;
}

function ReportTime({ value }: { value: string }) {
  return <time dateTime={value}>{dateTime.format(new Date(value))}</time>;
}

function DataItem({ label, children }: { label: string; children: ReactNode }) {
  return <div className="lab-data-item"><dt>{label}</dt><dd>{children}</dd></div>;
}

function Panel({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section className="lab-panel" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {children}
    </section>
  );
}

function IdList({ values }: { values?: string[] | null }) {
  if (values == null) return unknown;
  if (!values.length) return "Không có";
  return <ul className="lab-id-list">{values.map((id) => <li key={id}><code>{id}</code></li>)}</ul>;
}

function TraceTimeline({ traces }: { traces: LabDiagnostics["traces"] }) {
  const [filter, setFilter] = useState<TraceFilter>({ fromDate: "", toDate: "", turnId: "" });
  const matches = useMemo(() => traces && filterTraces(traces, filter), [traces, filter]);
  const invalidRange = Boolean(filter.fromDate && filter.toDate && filter.fromDate > filter.toDate);

  function setField(field: keyof TraceFilter, value: string) {
    setFilter((current) => ({ ...current, [field]: value }));
  }

  return (
    <Panel id="lab-trace-title" title="Dòng thời gian trace">
      {traces == null ? <p className="lab-muted">Chưa có báo cáo trace.</p> : (
        <>
          <fieldset className="lab-filters">
            <legend>Lọc trace · Giờ Việt Nam</legend>
            <label>
              Từ ngày
              <input type="date" value={filter.fromDate} onChange={(event) => setField("fromDate", event.target.value)}
                aria-invalid={invalidRange} aria-describedby={invalidRange ? "lab-trace-status" : undefined} />
            </label>
            <label>
              Đến ngày
              <input type="date" value={filter.toDate} onChange={(event) => setField("toDate", event.target.value)}
                aria-invalid={invalidRange} aria-describedby={invalidRange ? "lab-trace-status" : undefined} />
            </label>
            <label>
              Lượt xử lý
              <select value={filter.turnId} onChange={(event) => setField("turnId", event.target.value)}>
                <option value="">Tất cả lượt</option>
                {[...new Set(traces.map((trace) => trace.turnId))].map((turnId) => <option value={turnId} key={turnId}>{turnId}</option>)}
              </select>
            </label>
          </fieldset>
          <p id="lab-trace-status" role="status" className="lab-muted">
            {invalidRange ? "Ngày kết thúc phải bằng hoặc sau ngày bắt đầu."
              : matches?.length ? `${showCount(matches.length)} lượt có trace phù hợp.` : "Không có trace phù hợp."}
          </p>
          {!invalidRange && matches?.map(({ turnId, stages }, turnIndex) => (
            <section className="lab-turn" aria-labelledby={`lab-turn-${turnIndex}`} key={`${turnId}-${turnIndex}`}>
              <h3 id={`lab-turn-${turnIndex}`}><code>{turnId}</code></h3>
              <ol className="lab-event-list">
                {stages.map((stage, index) => (
                  <li key={`${stage.kind}-${index}`}>
                    <span className="lab-stage">{stageLabels[stage.kind]}</span>
                    <span className="lab-duration">{showCount(stage.durationMs)} ms</span>
                    <span className={`lab-stage-status lab-status-${stage.status}`}>{stageStatus[stage.status]}</span>
                  </li>
                ))}
              </ol>
            </section>
          ))}
        </>
      )}
    </Panel>
  );
}

export function DeveloperLab({ access }: { access?: LabAccess }) {
  const view = useMemo(() => getLabView(access), [access]);

  if (view.status === "forbidden") {
    return (
      <main className="lab-view">
        <header className="lab-heading"><h1>Developer Lab</h1></header>
        <section className="lab-denied" aria-labelledby="lab-access-title">
          <h2 id="lab-access-title">Cần quyền Developer Lab</h2>
          <p>Phiên này không có quyền Developer Lab.</p>
          <a href="/">Về Playground</a>
        </section>
      </main>
    );
  }

  const { disabledReason, model, registry, knowledge, usage, evaluation, traces } = view.diagnostics;
  const preview = view.status === "preview";
  return (
    <main className="lab-view">
      <header className="lab-heading">
        <div><h1>Developer Lab</h1><p className="lab-muted">Cấu hình và chẩn đoán · Chỉ đọc</p></div>
        <p className="lab-origin">{preview ? "DEMO · Dữ liệu mẫu" : "Báo cáo máy chủ"}</p>
      </header>
      {disabledReason && disabledReason !== model?.disabledReason && <p className="lab-notice">{disabledReason}</p>}

      <div className="lab-overview">
        <Panel id="lab-model-title" title="Cấu hình mô hình">
          <dl className="lab-data">
            <DataItem label="Ứng viên mô hình">{model?.maskedCandidate ?? "Chưa xác định"}</DataItem>
            <DataItem label="Giá ước tính mỗi yêu cầu">{showMoney(model?.estimatedRequestVnd)}</DataItem>
          </dl>
          {model?.disabledReason && <p className="lab-notice">{model.disabledReason}</p>}
        </Panel>

        <Panel id="lab-knowledge-title" title="Tri thức">
          <dl className="lab-data">
            <DataItem label="Trạng thái chỉ mục">{knowledge ? knowledgeStatus[knowledge.status] : "Chưa có báo cáo"}</DataItem>
            <DataItem label="Phiên bản chỉ mục">{knowledge?.generation ?? "Chưa xác định"}</DataItem>
            <DataItem label="Nguồn được duyệt">{showCount(knowledge?.approvedSources)}</DataItem>
            <DataItem label="Đoạn đã lập chỉ mục">{showCount(knowledge?.indexedChunks)}</DataItem>
            <DataItem label="Lượt truy xuất trong kỳ">{showCount(usage?.retrievalCalls)}</DataItem>
          </dl>
          {knowledge && <p className="lab-muted">Cập nhật <ReportTime value={knowledge.asOf} /></p>}
        </Panel>

        <Panel id="lab-registry-title" title="Quy tắc và kỹ năng">
          <dl className="lab-data">
            <DataItem label="Số quy tắc">{showCount(registry?.ruleCount)}</DataItem>
            <DataItem label="Quy tắc đang dùng"><IdList values={registry?.activeRuleIds} /></DataItem>
            <DataItem label="Số kỹ năng">{showCount(registry?.skillCount)}</DataItem>
            <DataItem label="Kỹ năng đang dùng"><IdList values={registry?.activeSkillIds} /></DataItem>
          </dl>
        </Panel>
      </div>

      <div className="lab-reports">
        <TraceTimeline traces={traces} />
        <div className="lab-report-stack">
          <Panel id="lab-usage-title" title="Mức sử dụng">
            {usage ? <p className="lab-muted"><ReportTime value={usage.fromTime} /> đến <ReportTime value={usage.toTime} /></p>
              : <p className="lab-muted">Chưa có báo cáo sử dụng.</p>}
            <dl className="lab-data">
              <DataItem label="Lần thử gọi mô hình">{showCount(usage?.modelAttempts)}</DataItem>
              <DataItem label="Lần gọi thành công">{showCount(usage?.modelSuccesses)}</DataItem>
              <DataItem label="Token đầu vào">{showCount(usage?.inputTokens)}</DataItem>
              <DataItem label="Token đầu ra">{showCount(usage?.outputTokens)}</DataItem>
              <DataItem label="Chi phí được báo cáo">{showMoney(usage?.reportedVnd)}</DataItem>
              <DataItem label="Chi phí ước tính">{showMoney(usage?.estimatedVnd)}</DataItem>
              {usage?.pricingVersion && <DataItem label="Phiên bản bảng giá">{usage.pricingVersion}</DataItem>}
            </dl>
          </Panel>

          <Panel id="lab-evaluation-title" title="Đánh giá">
            <p className="lab-muted">
              {evaluation ? <>{evaluationTypes[evaluation.type]} · <ReportTime value={evaluation.executedAt} /></> : "Chưa có báo cáo đánh giá."}
            </p>
            <dl className="lab-data">
              <DataItem label="Đạt">{showCount(evaluation?.passed)}</DataItem>
              <DataItem label="Không đạt">{showCount(evaluation?.failed)}</DataItem>
              <DataItem label="Bị chặn">{showCount(evaluation?.blocked)}</DataItem>
              <DataItem label="Chưa chạy">{showCount(evaluation?.notRun)}</DataItem>
            </dl>
            {preview && <p className="lab-muted">Đánh giá thật · Chưa có báo cáo</p>}
          </Panel>
        </div>
      </div>
    </main>
  );
}
