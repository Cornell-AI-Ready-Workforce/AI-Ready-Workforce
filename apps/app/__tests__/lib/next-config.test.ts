import nextConfig from "../../next.config"

describe("next config", () => {
  afterEach(() => {
    vi.unstubAllEnvs()
    vi.resetModules()
  })

  it("allows short org dev origins while retaining same-origin server actions", async () => {
    vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.ai-ready-workforce.ai.cornell.edu")
    vi.resetModules()
    const { default: configured } = await import("../../next.config")
    expect(configured.allowedDevOrigins).toEqual(expect.arrayContaining([
      "app.ai-ready-workforce.ai.cornell.edu",
      "*.app.ai-ready-workforce.ai.cornell.edu",
      "*.ai-ready-workforce.ai.cornell.edu",
    ]))
    expect(configured.experimental?.serverActions?.allowedOrigins).toBeUndefined()
  })

  it("blocks every frame navigation on every route", async () => {
    // source-html-v1 § Rendering: frame-src only, so srcdoc frames still run their scripts.
    expect(await nextConfig.headers?.()).toEqual([
      { source: "/(.*)", headers: [{ key: "Content-Security-Policy", value: "frame-src 'none'" }] },
    ])
  })

  it("allows local numeric dev origins used by release QA", () => {
    expect(nextConfig.allowedDevOrigins).toContain("127.0.0.1")
    expect(nextConfig.allowedDevOrigins).toContain("0.0.0.0")
  })

})
