/* global Vue */
(function () {
  const { defineComponent } = Vue;

  const LoginView = defineComponent({
    name: "LoginView",
    props: ["api"],
    emits: ["login", "toast"],
    data() {
      return {
        username: "quay01",
        password: "quay01",
        loading: false,
        health: null,
      };
    },
    mounted() {
      this.api.health().then((h) => (this.health = h)).catch(() => {});
    },
    methods: {
      async submit() {
        this.loading = true;
        try {
          const user = await this.api.login(this.username, this.password);
          this.$emit("login", user);
        } catch (e) {
          this.$emit("toast", e.message || "登录失败");
        } finally {
          this.loading = false;
        }
      },
    },
    template: `
    <section class="panel login-panel">
      <h1>码头值班登录</h1>
      <p class="muted">账号 quay01 / quay01 · COBS/SLIP 填充帧遥测</p>
      <form class="form-grid" @submit.prevent="submit">
        <label>值班账号<input v-model="username" autocomplete="username" /></label>
        <label>口令<input v-model="password" type="password" autocomplete="current-password" /></label>
        <button class="primary" :disabled="loading">{{ loading ? '校验中…' : '进入控制台' }}</button>
      </form>
      <p class="footnote" v-if="health">服务状态 {{ health.status }} · 库 {{ health.db }}</p>
    </section>`,
  });

  const FeedView = defineComponent({
    name: "FeedView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        berths: [],
        feeds: [],
        form: { berth_id: 1, hoist_label: "HOIST-01", payload: "QCARGO-吊具姿态|北岸|序列001" },
        lastResult: null,
      };
    },
    async mounted() {
      await this.refresh();
    },
    methods: {
      async refresh() {
        try {
          const b = await this.api.berths();
          this.berths = b.items || [];
          if (this.berths.length && !this.form.berth_id) {
            this.form.berth_id = this.berths[0].id;
          }
          const f = await this.api.feeds();
          this.feeds = f.items || [];
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async submitFeed() {
        try {
          const res = await this.api.feed({
            berth_id: Number(this.form.berth_id),
            hoist_label: this.form.hoist_label,
            payload: this.form.payload,
          });
          this.lastResult = res;
          this.$emit("toast", res.ok ? "投喂成功，已生成 SLIP 帧" : "投喂失败");
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    computed: {
      helpHtml() {
        return window.CobsquayHelp ? window.CobsquayHelp.renderHelp("feed") : "";
      },
    },
    template: `
    <section class="split">
      <div class="panel">
        <h2>吊次遥测投喂</h2>
        <p class="muted">明文载荷经 COBS 再 SLIP 封帧，供沙箱试解与正式升册。</p>
        <form class="form-grid" @submit.prevent="submitFeed">
          <label>泊位
            <select v-model="form.berth_id">
              <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }} · {{ b.name }}</option>
            </select>
          </label>
          <label>吊具标号<input v-model="form.hoist_label" /></label>
          <label>载荷文本<textarea v-model="form.payload" rows="4"></textarea></label>
          <button class="primary">生成填充帧并入库</button>
        </form>
        <div v-if="lastResult && lastResult.ok" class="result-card">
          <h3>最近帧摘要</h3>
          <p>feed #{{ lastResult.feed_id }} · 长 {{ lastResult.stuffed_len }} 字节</p>
          <pre class="hex">{{ lastResult.stuffed_hex }}</pre>
        </div>
        <div v-html="helpHtml"></div>
      </div>
      <div class="panel table-panel">
        <h3>近期投喂</h3>
        <table>
          <thead><tr><th>ID</th><th>泊位</th><th>吊具</th><th>预览</th><th>时间</th></tr></thead>
          <tbody>
            <tr v-for="row in feeds" :key="row.id">
              <td>{{ row.id }}</td><td>{{ row.berth_code }}</td><td>{{ row.hoist_label }}</td>
              <td class="mono">{{ row.payload_preview }}</td><td>{{ row.created_at }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>`,
  });

  const WrapConsole = defineComponent({
    name: "WrapConsole",
    props: ["api"],
    emits: ["toast", "load-sample"],
    data() {
      return {
        caseId: "QY-STUFF-WRAP-04",
        detail: null,
        policyLabel: "",
        budgetMs: 100,
        busy: "",
        pollMs: null,
        pressure: null,
        pressureRunning: false,
      };
    },
    async mounted() {
      await this.refresh();
      try {
        const p = await this.api.wrapPolicy();
        this.policyLabel = p.policy_label || "";
        this.budgetMs = p.poll_p99_budget_ms || 100;
      } catch (e) {
        /* 旧后端无此接口时静默 */
      }
    },
    computed: {
      analysis() {
        return this.detail ? this.detail.analysis : null;
      },
      checks() {
        return (this.detail && this.detail.consistency && this.detail.consistency.checks) || [];
      },
      stateMeta() {
        const s = this.detail ? this.detail.state : "awaiting_arrival";
        const map = {
          awaiting_arrival: { text: "待到达", cls: "warn" },
          held: { text: "停住·零增·草稿待裁定", cls: "warn" },
          adjudicated_legal: { text: "已裁定·仅保留合法段", cls: "ok" },
          rejected: { text: "已驳回", cls: "bad" },
          clear: { text: "非回绕帧", cls: "ok" },
        };
        return map[s] || { text: s, cls: "warn" };
      },
      consistencyOk() {
        return !!(this.detail && this.detail.consistency && this.detail.consistency.consistent);
      },
      claimRows() {
        const a = this.analysis;
        if (!a || !a.header) return [];
        const h = a.header;
        const c = a.claim || {};
        const b = a.buffer || {};
        const legal = a.legal_segment || {};
        return [
          { k: "magic / 版本 / 案号", v: `${h.magic_hex} · v${h.schema_version} · #${h.case_no}` },
          { k: "泊位", v: `berth_id=${h.berth_id}（${this.detail && this.detail.berth ? this.detail.berth.code : "B-A1"} 北岸干线）` },
          { k: "回绕声称原始字节", v: `${c.raw_hex || h.claim_raw_hex}（claim_width=${h.claim_width}）`, bad: true },
          { k: "无符号正向读法", v: `u8=${c.u8} → 声称跨度超过缓冲 ${b.declared_len}B`, bad: true },
          { k: "有符号反向读法", v: `i8=${c.signed_i8}（反向长度，方向向后）`, bad: true },
          { k: "缓冲实测", v: `声明 ${b.declared_len}B / 实有 ${b.actual_len}B` },
          { k: "合法吊具段", v: legal.valid ? `${legal.frame_len}B SLIP+COBS 帧 · 载荷 ${legal.payload_text || legal.payload_hex}` : "未找到可往返合法帧", ok: legal.valid },
          { k: "回绕填充尾", v: `${b.wrap_tail_len}B（绕回去的填充计数，不是新吊具段）`, bad: true },
        ];
      },
    },
    methods: {
      async refresh() {
        try {
          this.detail = await this.api.wrapCase(this.caseId);
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async arrive() {
        this.busy = "arrive";
        try {
          const d = await this.api.wrapArrive({ case_id: this.caseId });
          this.detail = d;
          this.$emit(
            "toast",
            d.state === "held"
              ? "回绕声称到达：确认窗零增、正式册零增，回绕段入拒帧廊草稿"
              : "案件当前状态：" + d.state
          );
        } catch (e) {
          this.$emit("toast", (e.payload && e.payload.detail) || e.message);
        } finally {
          this.busy = "";
        }
      },
      async pollOnce() {
        const t = performance.now();
        try {
          const r = await this.api.wrapPoll({ case_id: this.caseId });
          this.pollMs = performance.now() - t;
          this.$emit(
            "toast",
            `高压轮询拒并 merge_allowed=${r.merge_allowed} · ${this.pollMs.toFixed(1)}ms · 窗增 ${r.window_added}`
          );
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async runPressure() {
        this.pressureRunning = true;
        this.pressure = null;
        const CONC = 20;
        const PER = 10;
        const samples = [];
        const worker = async () => {
          for (let i = 0; i < PER; i += 1) {
            const t = performance.now();
            await this.api.wrapPoll({ case_id: this.caseId });
            samples.push(performance.now() - t);
          }
        };
        const groups = [];
        for (let g = 0; g < CONC; g += 1) groups.push(worker());
        try {
          await Promise.all(groups);
          samples.sort((a, b) => a - b);
          const at = (p) => samples[Math.min(samples.length - 1, Math.floor((samples.length - 1) * p))];
          const p50 = at(0.5);
          const p99 = at(0.99);
          const max = samples[samples.length - 1];
          this.pressure = { n: samples.length, p50, p99, max, budget: this.budgetMs, pass: p99 <= this.budgetMs };
          this.$emit(
            "toast",
            this.pressure.pass
              ? `轮询压测 ${samples.length} 次：p99=${p99.toFixed(1)}ms ≤ 预算 ${this.budgetMs}ms`
              : `轮询压测 p99=${p99.toFixed(1)}ms 越预算 ${this.budgetMs}ms`
          );
        } catch (e) {
          this.$emit("toast", e.message);
        } finally {
          this.pressureRunning = false;
        }
      },
      async adjudicate(decision) {
        this.busy = decision;
        try {
          const r = await this.api.wrapAdjudicate({ case_id: this.caseId, decision });
          if (r.ok === false) {
            this.$emit("toast", r.message || r.error || "裁定失败");
          } else if (r.idempotent) {
            this.$emit("toast", "该案件已裁定：幂等返回既有序 " + r.sequence_no + "，不重复写册");
          } else if (decision === "retain_legal") {
            this.$emit("toast", `裁定完成：仅保留未回绕合法段，正式吊次序 ${r.sequence_no}`);
          } else {
            this.$emit("toast", "已驳回回绕段，确认窗与册面保持零增");
          }
          await this.refresh();
        } catch (e) {
          this.$emit("toast", (e.payload && e.payload.detail) || e.message);
        } finally {
          this.busy = "";
        }
      },
      loadSample() {
        if (this.detail && this.detail.stream_hex) {
          this.$emit("load-sample", this.detail.stream_hex);
        }
      },
      fmtMs(v) {
        return v == null ? "—" : Number(v).toFixed(1) + " ms";
      },
    },
    template: `
    <section class="wrap-card">
      <div class="wrap-head">
        <h3>刀4 · 填充回绕确认窗 <span class="wrap-issue">cobsquay-04 / QY-STUFF-WRAP-04</span></h3>
        <span :class="['pill', stateMeta.cls]">{{ stateMeta.text }}</span>
      </div>
      <p class="muted wrap-policy">{{ policyLabel || "乙路径 · 回绕段入拒帧廊草稿，裁定后仅保留未回绕合法吊具段（单选口径）" }}
        · 口径单选，系统不提供甲乙切换。</p>

      <div class="wrap-stats">
        <div class="wrap-stat"><span class="wrap-stat-k">确认窗增量</span>
          <span :class="['wrap-stat-v', detail && detail.window_added > 0 ? 'ok' : 'zero']">{{ detail ? detail.window_added : 0 }}</span></div>
        <div class="wrap-stat"><span class="wrap-stat-k">册面基线 → 当前</span>
          <span class="wrap-stat-v mono">{{ detail && detail.ledger ? detail.ledger.baseline_count : '—' }} → {{ detail && detail.ledger ? detail.ledger.current_count : '—' }}</span></div>
        <div class="wrap-stat"><span class="wrap-stat-k">轮询拒并</span>
          <span class="wrap-stat-v bad">merge_allowed=false</span></div>
        <div class="wrap-stat"><span class="wrap-stat-k">尾延迟预算 p99</span>
          <span class="wrap-stat-v mono">{{ budgetMs }} ms</span></div>
      </div>

      <table class="wrap-facts">
        <thead><tr><th>声称 / 缓冲项</th><th>canonical 解析值（与后端同源）</th><th>判定</th></tr></thead>
        <tbody>
          <tr v-for="row in claimRows" :key="row.k">
            <td>{{ row.k }}</td>
            <td class="mono">{{ row.v }}</td>
            <td><span :class="['pill', row.bad ? 'bad' : (row.ok === false ? 'warn' : 'ok')]">{{ row.bad ? '对不上/回绕' : (row.ok === false ? '待解' : '合法') }}</span></td>
          </tr>
        </tbody>
      </table>

      <div v-if="analysis && analysis.mismatches && analysis.mismatches.length" class="result-card bad wrap-mismatch">
        <h4>回绕声称与缓冲不一致（canonical 唯一读法）</h4>
        <ul><li v-for="(m, i) in analysis.mismatches" :key="i">{{ m }}</li></ul>
        <p class="muted">两路朴素读法（u8 正向 255 / i8 反向 -1）均标记 <b>accepted=false</b>，不得并窗；填充绕回去不是新的一段吊具数据。</p>
      </div>

      <div class="wrap-actions">
        <button class="ghost" :disabled="!!busy" @click="loadSample">① 载入样本到帧框并试解</button>
        <button class="primary" :disabled="!!busy" @click="arrive">{{ busy === 'arrive' ? '到达处理中…' : '② 回绕声称到达（禁并窗·入草稿）' }}</button>
        <button class="ghost" :disabled="pressureRunning" @click="pollOnce">③ 单次轮询拒并{{ pollMs != null ? ' · ' + fmtMs(pollMs) : '' }}</button>
        <button class="ghost" :disabled="pressureRunning" @click="runPressure">{{ pressureRunning ? '压测中…' : '③ 高压轮询压测 200 次' }}</button>
        <button class="primary" :disabled="!!busy || (detail && detail.state === 'adjudicated_legal')" @click="adjudicate('retain_legal')">④ 裁定：仅保留未回绕合法段（一次）</button>
        <button class="ghost danger" :disabled="!!busy || (detail && detail.state === 'rejected')" @click="adjudicate('reject')">裁定驳回回绕段</button>
      </div>

      <div v-if="pressure" :class="['result-card', pressure.pass ? 'ok' : 'bad']">
        <h4>高压轮询尾延迟（浏览器实测，与脚本同口径百分位）</h4>
        <p>n={{ pressure.n }} · p50={{ fmtMs(pressure.p50) }} · p99=<b>{{ fmtMs(pressure.p99) }}</b> · max={{ fmtMs(pressure.max) }} · 预算 {{ pressure.budget }}ms →
          <span :class="['pill', pressure.pass ? 'ok' : 'bad']">{{ pressure.pass ? '预算内 PASS' : '越线 FAIL' }}</span></p>
      </div>

      <div v-if="checks.length" :class="['result-card', consistencyOk ? 'ok' : 'bad']">
        <h4>终态三处同源一致：<span :class="consistencyOk ? 'wrap-ok-text' : 'wrap-bad-text'">{{ consistencyOk ? '一致 ✓' : '不一致 ✗（假绿）' }}</span></h4>
        <ul class="wrap-checks">
          <li v-for="c in checks" :key="c.name"><span :class="c.ok ? 'wrap-ok-text' : 'wrap-bad-text'">{{ c.ok ? '✓' : '✗' }}</span> {{ c.detail }}</li>
        </ul>
        <p class="muted" v-if="detail.surfaces">
          声称面={{ detail.surfaces.wrap_claim_surface.reading }} ｜
          并窗面={{ detail.surfaces.confirmation_window_surface.state }}+{{ detail.surfaces.confirmation_window_surface.window_added }} ｜
          册外面=拒帧草稿 {{ detail.surfaces.ledger_outside_surface.refuse_draft_status || '—' }} / 册增量 {{ detail.surfaces.ledger_outside_surface.ledger_delta }}
        </p>
      </div>
    </section>`,
  });

  const SandboxView = defineComponent({
    name: "SandboxView",
    components: { WrapConsole },
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        feeds: [],
        frameHex: "",
        feedId: null,
        result: null,
        cuts: [],
      };
    },
    async mounted() {
      try {
        const f = await this.api.feeds();
        this.feeds = f.items || [];
        if (this.feeds[0]) {
          this.feedId = this.feeds[0].id;
          this.frameHex = this.feeds[0].stuffed_hex;
        }
        const c = await this.api.cuts();
        this.cuts = c.items || [];
      } catch (e) {
        this.$emit("toast", e.message);
      }
    },
    methods: {
      pickFeed(id) {
        const row = this.feeds.find((x) => x.id === id);
        if (row) this.frameHex = row.stuffed_hex;
      },
      async runDecode() {
        try {
          this.result = await this.api.sandbox({ frame_hex: this.frameHex, feed_id: this.feedId });
          this.$emit("toast", this.result.decode_ok ? "沙箱试解通过" : "试解失败，见详情");
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async probeCut(id) {
        try {
          const r = await this.api.cutProbe(id, { frame_hex: this.frameHex });
          if (id === 4 && this.$refs.wrapConsole) {
            await this.$refs.wrapConsole.refresh();
          }
          const extra = id === 4 && r.surfaces_consistent ? " · 三处同源一致" : "";
          this.$emit("toast", "刀" + id + " → " + r.status + extra);
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      loadWrapSample(hex) {
        this.frameHex = hex;
        this.result = null;
        this.runDecode();
      },
      onWrapToast(msg) {
        this.$emit("toast", msg);
      },
    },
    template: `
    <section class="panel">
      <h2>填充帧沙箱</h2>
      <p class="muted">在此试解 SLIP+COBS，不写正式吊次册；十五刀探测返回 pending。</p>
      <div class="sandbox-grid">
        <label>关联投喂
          <select v-model="feedId" @change="pickFeed(Number(feedId))">
            <option v-for="f in feeds" :key="f.id" :value="f.id">#{{ f.id }} {{ f.hoist_label }}</option>
          </select>
        </label>
        <label>帧十六进制<textarea v-model="frameHex" rows="6" class="mono"></textarea></label>
        <button class="primary" @click="runDecode">试解帧</button>
      </div>
      <div v-if="result" class="result-card" :class="{ ok: result.decode_ok, bad: !result.decode_ok }">
        <h3>试解结果</h3>
        <p>通过：{{ result.decode_ok ? '是' : '否' }}</p>
        <p v-if="result.slip_error">SLIP：{{ result.slip_error }}</p>
        <p v-if="result.cobs_error">COBS：{{ result.cobs_error }}</p>
        <p v-if="result.roundtrip">往返载荷 {{ result.roundtrip.payload_hex }}</p>
      </div>
      <div class="cuts-grid">
        <button v-for="c in cuts" :key="c.cut_id" class="ghost" @click="probeCut(c.cut_id)">
          刀{{ c.cut_id }} {{ c.title }}
        </button>
      </div>
      <wrap-console ref="wrapConsole" :api="api" @toast="onWrapToast" @load-sample="loadWrapSample"></wrap-console>
    </section>`,
  });

  const FormalView = defineComponent({
    name: "FormalView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return { items: [], feedId: "", versionId: 1, wrap: null };
    },
    async mounted() {
      await Promise.all([this.load(), this.loadWrap()]);
    },
    methods: {
      async load() {
        try {
          const res = await this.api.formalList();
          this.items = res.items || [];
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async loadWrap() {
        try {
          const res = await this.api.wrapCases();
          this.wrap = (res.items || []).find((x) => x.case_id === "QY-STUFF-WRAP-04") || null;
        } catch (e) {
          /* 刀4 接口缺失时不阻塞册面 */
        }
      },
      async commit() {
        try {
          const res = await this.api.formalCommit({
            feed_id: Number(this.feedId),
            frame_version_id: Number(this.versionId),
          });
          this.$emit("toast", res.ok ? "已写入正式册 序" + res.sequence_no : res.error || "失败");
          await this.load();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <section class="panel">
      <h2>正式吊次册</h2>
      <p class="muted">仅 decode 通过且版本已登记之投喂可升册。刀4 口径：填充回绕声称禁并入确认窗，回绕字节永不计吊次。</p>
      <div v-if="wrap" :class="['wrap-strip', wrap.consistent ? 'ok' : 'bad']">
        <span class="pill" :class="wrap.state === 'adjudicated_legal' ? 'ok' : (wrap.state === 'rejected' ? 'bad' : 'warn')">
          cobsquay-04 · {{ wrap.state }}
        </span>
        <span>口径 {{ wrap.policy }}</span>
        <span>确认窗增量 <b>{{ wrap.window_added }}</b></span>
        <span>正式条目 #{{ wrap.formal_entry_id || '—' }}</span>
        <span :class="wrap.consistent ? 'wrap-ok-text' : 'wrap-bad-text'">{{ wrap.consistent ? '三处同源一致' : '同源不一致·假绿' }}</span>
        <span class="muted">回绕合法段经拒帧廊裁定后才在此出现且仅一次</span>
      </div>
      <div class="inline-form">
        <label>投喂 ID<input v-model="feedId" /></label>
        <label>帧版本<input v-model="versionId" type="number" min="1" /></label>
        <button class="primary" @click="commit">确认升册</button>
        <button class="ghost" @click="load(); loadWrap()">刷新</button>
      </div>
      <table>
        <thead><tr><th>序</th><th>泊位</th><th>吊具</th><th>版本</th><th>载荷</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="row in items" :key="row.id" :class="{ 'wrap-legal-row': row.hoist_label === 'HOIST-QY-04' }">
            <td>{{ row.sequence_no }}</td>
            <td>{{ row.berth_code }}</td>
            <td>{{ row.hoist_label }}</td>
            <td>{{ row.version_label }}</td>
            <td class="mono">{{ row.payload_hex }}</td>
            <td>{{ row.committed_at }}</td>
          </tr>
          <tr v-if="!items.length"><td colspan="6" class="muted">册面暂无正式吊次（种子基线为零）。</td></tr>
        </tbody>
      </table>
    </section>`,
  });

  const RefuseView = defineComponent({
    name: "RefuseView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return { items: [], summary: {}, probeHex: "c0c0", actingId: null };
    },
    async mounted() {
      await this.reload();
    },
    computed: {
      draftCount() {
        return this.items.filter((r) => r.status === "draft").length;
      },
    },
    methods: {
      async reload() {
        try {
          const res = await this.api.refuseList();
          this.items = res.items || [];
          this.summary = res.summary || {};
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async probe() {
        try {
          await this.api.refuseProbe({ frame_hex: this.probeHex, source: "ui" });
          this.$emit("toast", "已探测帧");
          await this.reload();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async adjudicateRow(row, decision) {
        this.actingId = row.id;
        try {
          const r = await this.api.wrapAdjudicate({ case_id: row.case_id, decision });
          if (r.ok === false) {
            this.$emit("toast", r.message || r.error || "裁定失败");
          } else if (r.idempotent) {
            this.$emit("toast", "已裁定过，幂等返回，不重复写册");
          } else {
            this.$emit(
              "toast",
              decision === "retain_legal"
                ? "裁定完成：合法吊具段已保留一次（序 " + r.sequence_no + "）"
                : "已驳回回绕草稿"
            );
          }
          await this.reload();
        } catch (e) {
          this.$emit("toast", (e.payload && e.payload.detail) || e.message);
        } finally {
          this.actingId = null;
        }
      },
      pillClass(row) {
        if (row.status === "draft") return "warn";
        if (row.status === "adjudicated_legal") return "ok";
        if (row.status === "rejected") return "bad";
        return "bad";
      },
      reasonLabel(code) {
        const map = {
          decode_fail: "解码失败",
          missing_leading_end: "缺起始END",
          missing_trailing_end: "缺结束END",
          esc_truncated: "ESC半截",
          esc_bad_follow: "ESC后继非法",
          cobs_code_oob: "COBS码点越界",
          tail_garbage: "帧尾垃圾",
          empty_frame: "空帧",
          bad_hex: "十六进制非法",
          stuff_wrap_reverse_length: "填充回绕反向长度",
        };
        return map[code] || "";
      },
    },
    template: `
    <section class="panel">
      <h2>拒帧廊</h2>
      <p class="muted">展示被拒帧与原因，禁止与正式册混读假绿。刀4 回绕段先入草稿，裁定前确认窗不得并入。</p>
      <p>累计 {{ summary.total || 0 }} 条 · <span class="pill warn" v-if="draftCount">回绕草稿 {{ draftCount }} 条待裁定</span><span class="pill ok" v-else>无待裁定回绕草稿</span></p>
      <div class="inline-form">
        <input v-model="probeHex" class="mono wide" />
        <button @click="probe">探测并登记</button>
      </div>
      <table>
        <thead><tr><th>来源</th><th>原因</th><th>说明</th><th>帧</th><th>裁定操作</th></tr></thead>
        <tbody>
          <tr v-for="row in items" :key="row.id" :class="{ 'wrap-draft-row': row.status === 'draft' }">
            <td>{{ row.source }}</td>
            <td>
              <span :class="['pill', pillClass(row)]">{{ row.display_status }}</span>
              <div class="reason-code mono small">{{ row.reason_code }}<template v-if="reasonLabel(row.reason_code)"> · {{ reasonLabel(row.reason_code) }}</template></div>
            </td>
            <td>{{ row.reason_text }}</td>
            <td class="mono small">{{ row.frame_hex }}</td>
            <td>
              <template v-if="row.status === 'draft' && row.case_id">
                <button class="primary small-btn" :disabled="actingId === row.id" @click="adjudicateRow(row, 'retain_legal')">裁定保留合法段</button>
                <button class="ghost small-btn danger" :disabled="actingId === row.id" @click="adjudicateRow(row, 'reject')">驳回</button>
              </template>
              <span class="muted" v-else-if="row.case_id">{{ row.status === 'adjudicated_legal' ? '已终态·合法段入册' : '已终态' }}</span>
              <span class="muted" v-else>—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </section>`,
  });

  const LinePerfView = defineComponent({
    name: "LinePerfView",
    props: ["api"],
    emits: ["toast"],
    data() {
      return {
        board: { samples: [], aggregate: {} },
        form: { berth_id: 1, bps: 110000, budget_bps: 128000 },
        berths: [],
      };
    },
    async mounted() {
      try {
        const b = await this.api.berths();
        this.berths = b.items || [];
      } catch (e) {
        /* ignore */
      }
      await this.refresh();
    },
    methods: {
      async refresh() {
        try {
          this.board = await this.api.lineBoard();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
      async sample() {
        try {
          await this.api.lineSample({
            berth_id: Number(this.form.berth_id),
            bps: Number(this.form.bps),
            budget_bps: Number(this.form.budget_bps),
          });
          this.$emit("toast", "已记录线速采样");
          await this.refresh();
        } catch (e) {
          this.$emit("toast", e.message);
        }
      },
    },
    template: `
    <section class="panel">
      <h2>线速稳定板</h2>
      <p class="muted">对比预算线速与实测，越阈不得标齐套绿。</p>
      <div class="stats">
        <div class="stat">均值 {{ Number(board.aggregate.avg_bps || 0).toFixed(0) }} bps</div>
        <div class="stat">峰值 {{ Number(board.aggregate.peak_bps || 0).toFixed(0) }} bps</div>
        <div class="stat">越阈次数 {{ board.aggregate.over_count || 0 }}</div>
      </div>
      <div class="inline-form">
        <select v-model="form.berth_id">
          <option v-for="b in berths" :key="b.id" :value="b.id">{{ b.code }}</option>
        </select>
        <input v-model="form.bps" type="number" placeholder="实测 bps" />
        <input v-model="form.budget_bps" type="number" placeholder="预算 bps" />
        <button class="primary" @click="sample">录入采样</button>
      </div>
      <table>
        <thead><tr><th>泊位</th><th>实测</th><th>预算</th><th>稳定</th><th>齐套</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="s in board.samples" :key="s.id">
            <td>{{ s.berth_code }}</td>
            <td>{{ s.bps }}</td>
            <td>{{ s.budget_bps }}</td>
            <td>{{ s.stable_label }}</td>
            <td><span :class="['pill', s.kit_green && s.stable ? 'ok' : 'warn']">{{ s.kit_label }}</span></td>
            <td>{{ s.sampled_at }}</td>
          </tr>
        </tbody>
      </table>
    </section>`,
  });

  window.CobsquayViews = {
    LoginView,
    FeedView,
    SandboxView,
    WrapConsole,
    FormalView,
    RefuseView,
    LinePerfView,
  };
})();