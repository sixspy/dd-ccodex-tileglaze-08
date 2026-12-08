const LoginView = {
  props: ["api"],
  data() {
    return { username: "glaze01", password: "glaze01", err: "" };
  },
  methods: {
    async submit() {
      this.err = "";
      try {
        const r = await this.api("/api/login", {
          method: "POST",
          body: JSON.stringify({ username: this.username, password: this.password }),
        });
        this.$emit("logged-in", r);
      } catch (e) { this.err = String(e.message || e); }
    },
    fill(u, p) { this.username = u; this.password = p; },
  },
  template: `
  <section class="login-card">
    <h2>施釉线席位登录</h2>
    <label>工号<input v-model="username" @keyup.enter="submit" /></label>
    <label>口令<input v-model="password" type="password" @keyup.enter="submit" /></label>
    <button @click="submit">进入 MES</button>
    <p class="err" v-if="err">{{ err }}</p>
    <div class="seat-hint">
      <p>演示席位（点击填充）：</p>
      <button type="button" class="seat-link" @click="fill('glaze01','glaze01')">glaze01 / glaze01 · 淋釉调度</button>
      <button type="button" class="seat-link" @click="fill('kiln01','kiln01')">kiln01 / kiln01 · 窑操班长</button>
      <button type="button" class="seat-link" @click="fill('view01','view01')">view01 / view01 · 只读质检（核对标记/退回调度条）</button>
    </div>
  </section>
  `,
};
