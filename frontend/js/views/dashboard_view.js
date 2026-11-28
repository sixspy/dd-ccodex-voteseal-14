window.VSDashboard = {
  props: ["refreshKey"],
  data() { return { d: null, consistency: null, err: "" }; },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      try {
        this.d = await VSApi.dashboard();
        this.consistency = await VSApi.reportCancelConsistency();
        this.err = "";
      }
      catch (e) { this.err = e.message; }
    }
  },
  template: `
  <div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="panel" v-if="consistency && !consistency.healthy" style="border-color:#c0392b">
      <h2>取消时锁账实核销 · 异常 {{ consistency.drift_count }}</h2>
      <p class="msg err">存在「时锁已取消而提案仍排队」的双态分裂，漏斗待执行数不可信，请到治理报表页核对时锁号与提案离队态。</p>
      <div class="table-wrap">
        <table>
          <thead><tr><th>时锁号</th><th>时锁态</th><th>提案</th><th>提案态</th></tr></thead>
          <tbody>
            <tr v-for="r in consistency.drifts" :key="r.queue_id">
              <td>{{ r.timelock_code }}</td><td>{{ r.queue_status }}</td>
              <td>{{ r.proposal_code }}</td><td>{{ r.proposal_status }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <div class="grid-cards" v-if="d">
      <div class="stat" v-for="(v,k) in {
        '议事会': d.councils,
        '活跃委托人': d.active_delegates,
        '冻结快照': d.frozen_snapshots,
        '时锁排队': d.timelock_queued,
        '可执行': d.timelock_ready,
        '执行回执': d.receipts,
        '否决': d.vetoes,
        '争用锁': d.open_locks
      }" :key="k"><div class="k">{{ k }}</div><div class="v">{{ v }}</div></div>
    </div>
    <div class="panel" v-if="d">
      <h2>骨架</h2>
      <p>{{ d.skeleton }}</p>
      <p class="msg">领域 {{ d.domain }} · {{ d.sub }}</p>
      <h2>提案状态分布</h2>
      <div class="grid-cards">
        <div class="stat" v-for="(v,k) in d.proposals_by_status" :key="k">
          <div class="k">{{ k }}</div><div class="v">{{ v }}</div>
        </div>
      </div>
    </div>
  </div>`
};
