window.VSTimelock = {
  data() {
    return { rows: [], props: {}, consistency: null, err: "", form: { code: "", proposal_id: 2, note: "" } };
  },
  async mounted(){ await this.load(); },
  methods: {
    async load(){
      try{
        this.rows = await VSApi.timelock();
        const list = await VSApi.proposals();
        this.props = Object.fromEntries(list.map(p => [p.id, p]));
        this.consistency = await VSApi.reportCancelConsistency();
        this.err="";
      } catch(e){ this.err=e.message; }
    },
    async enqueue(){ try{ await VSApi.enqueue(this.form); await this.load(); } catch(e){ this.err=e.message; } },
    async ready(id){ try{ await VSApi.markReady(id); await this.load(); } catch(e){ this.err=e.message; } },
    async cancel(id){
      try{
        await VSApi.cancelQueue(id);
        await this.load();
      } catch(e){ this.err=e.message; }
    },
    isDrift(r){
      return this.consistency && this.consistency.drifts.some(d => d.queue_id === r.id);
    },
    propStatus(r){ return (this.props[r.proposal_id] || {}).status || "-"; },
    fmt(ts){ return ts ? new Date(ts*1000).toLocaleString() : "-"; }
  },
  template: `
  <div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="panel" v-if="consistency && !consistency.healthy" style="border-color:#c0392b">
      <h2>账实核销告警 {{ consistency.drift_count }}</h2>
      <p class="msg err">下表标红行存在时锁态与提案态分裂（取消漏回写），须以时锁取消口联拒修复，禁止只看本页角标。</p>
    </div>
    <div class="panel">
      <h2>入队时锁</h2>
      <div class="form-row">
        <div class="field"><label>编号</label><input v-model="form.code" /></div>
        <div class="field"><label>已通过提案 ID</label><input type="number" v-model.number="form.proposal_id" /></div>
      </div>
      <button class="btn" @click="enqueue">入队</button>
    </div>
    <div class="panel">
      <h2>时锁队列</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>时锁号</th><th>提案</th><th>时锁态</th><th>提案离队态</th><th>ETA</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="r in rows" :key="r.id" :style="isDrift(r) ? 'background:rgba(192,57,43,0.12)' : ''">
              <td>{{ r.code }}</td><td>{{ r.proposal_id }}</td>
              <td><span class="tag" :class="r.status==='ready'?'ok':(r.status==='queued'?'warn':(r.status==='cancelled'?'bad':''))">{{ r.status }}</span></td>
              <td>
                <span class="tag" :class="propStatus(r)==='queued' ? 'warn' : (propStatus(r)==='cancelled' ? 'bad' : '')">{{ propStatus(r) }}</span>
                <span class="msg err" v-if="isDrift(r)"> · 分裂</span>
              </td>
              <td>{{ fmt(r.eta_at) }}</td>
              <td>
                <button class="btn ghost" v-if="r.status==='queued'" @click="ready(r.id)">标为可执行</button>
                <button class="btn ghost" v-if="['queued','ready'].includes(r.status)" @click="cancel(r.id)">取消（联拒回写）</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="msg ok" v-if="consistency && consistency.healthy">账实同源：所有取消均已同事务回写提案离队，无分裂。</p>
    </div>
  </div>`
};
