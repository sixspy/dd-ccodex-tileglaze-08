const CarsView = {
  props: ["api", "user"],
  data() {
    return { items: [], err: "", msg: "", busyId: null };
  },
  async mounted() { await this.load(); },
  methods: {
    isViewer() { return !this.user || this.user.role === "viewer"; },
    async load() {
      try {
        const r = await this.api("/api/mes/cars");
        this.items = r.items || [];
      } catch (e) { this.err = String(e.message || e); }
    },
    async loadGuarded(car, stage) {
      if (!car.current_run_no) { this.err = `${car.car_no} 未挂批次`; return; }
      this.err = ""; this.msg = ""; this.busyId = car.car_no;
      try {
        const r = await this.api(`/api/mes/cars/${car.car_no}/load`, {
          method: "POST",
          body: JSON.stringify({ run_no: car.current_run_no, stage }),
        });
        this.msg = `${car.car_no} 守卫放行：${r.car.load_status}`;
        await this.load();
      } catch (e) {
        this.err = `${car.car_no} 装车守卫拦截：${String(e.message || e)}`;
      } finally { this.busyId = null; }
    },
  },
  template: `
  <section>
    <div class="mes-filter-bar">
      <span style="color:var(--fg-dim);font-size:0.85rem">窑车页核对：K-11 挂 TG-2026-1204-02（试样红圈），靠近窑口也不得当成可售装进窑</span>
      <button @click="load">刷新</button>
    </div>
    <p class="ok-msg" v-if="msg">{{ msg }}</p>
    <p class="err" v-if="err">{{ err }}</p>
    <section class="mes-table-wrap">
    <table class="mes-data">
      <thead><tr><th>窑车号</th><th>已清扫</th><th>窑压正常</th><th>装车态</th><th>当前批次</th><th>试片章</th><th>出售栏</th><th>备注</th><th>窑口守卫</th></tr></thead>
      <tbody>
        <tr v-for="c in items" :key="c.car_no">
          <td>{{ c.car_no }}</td>
          <td>{{ c.cleaned ? "是" : "否" }}</td>
          <td>{{ c.pressure_ok ? "是" : "否" }}</td>
          <td><span class="status-pill" :class="c.load_status">{{ c.load_status }}</span></td>
          <td>{{ c.current_run_no || "—" }}</td>
          <td>
            <span v-if="c.current_trial_present" class="trial-stamp">试片章<span class="trial-red-dot"></span></span>
            <span v-else class="marker-empty">—</span>
          </td>
          <td>
            <span v-if="c.current_sale_visible" class="sale-tag">可售批次</span>
            <span v-else class="marker-empty">（空）</span>
          </td>
          <td>{{ c.sweep_note || "—" }}</td>
          <td>
            <button v-if="!isViewer() && c.current_run_no" class="act-btn yi"
                    :disabled="busyId === c.car_no"
                    @click="loadGuarded(c, 'kiln_mouth')">靠近窑口试装</button>
            <span v-else class="marker-empty">只读核对</span>
          </td>
        </tr>
      </tbody>
    </table>
    </section>
  </section>
  `,
};
