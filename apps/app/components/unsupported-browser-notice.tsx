const NOTICE_ID = "aiw-unsupported-browser"

// Owner lock L319, verbatim: "Your browser is too old for the study. Please
// use the latest version of Chrome, Edge, Firefox, or Safari, and try again."
// The first sentence takes the heading style and the second the body style,
// as on the link-unavailable page.
const HEADING = "Your browser is too old for the study."
const BODY = "Please use the latest version of Chrome, Edge, Firefox, or Safari, and try again."

// GitHub #392: below the Next.js 16 minimum (Chrome/Edge 111, Firefox 111,
// Safari 16.4 — next/dist/docs/03-architecture/supported-browsers.md) the app
// bundle can fail before render and leave a blank page. This check runs before
// hydration without the bundle, so it stays ES5 that any browser can parse.
// Each probe sets one floor (MDN browser-compat-data):
// HTMLElement.translate arrived in Firefox 111 (Chrome 19, Safari 6);
// CSS trigonometric functions arrived in Chrome 111 (Firefox 108, Safari 15.4);
// RegExp lookbehind arrived in Safari 16.4 (Chrome 62, Firefox 78). The RegExp
// is built from a string so an old parser cannot reject the whole script.
// When any probe fails, the notice is shown and every other <body> child is
// hidden, including content that streams in later. The dark rules repeat the
// root register's `.dark` values for the theme bootstrap's `dark` class.
const UNSUPPORTED_BROWSER_SCRIPT = `(function () {
var supported = false;
try {
supported = "translate" in document.documentElement
&& CSS.supports("width", "calc(1px * sin(0))")
&& new RegExp("(?<=a)b").test("ab");
} catch (error) {}
if (supported) return;
var style = document.createElement("style");
style.textContent = "body>:not(#${NOTICE_ID}){display:none!important}"
+ ".dark #${NOTICE_ID}{background:#161511!important}"
+ ".dark #${NOTICE_ID}>div>div{background:#1e1c17!important;border-color:#2f2c24!important;box-shadow:rgba(0,0,0,0.5) 0 15px 35px 0!important}"
+ ".dark #${NOTICE_ID} h1{color:#e9e6de!important}"
+ ".dark #${NOTICE_ID} p{color:#a09a8d!important}";
document.head.appendChild(style);
document.getElementById("${NOTICE_ID}").removeAttribute("hidden");
})();`

export function UnsupportedBrowserNotice() {
  // Owner exception to the no-inline-style rule (DESIGN.md §9): an old browser
  // may not apply the app stylesheet, custom properties, or Tailwind output, so
  // the card carries the root register's light values (globals.css `:root`) as
  // literals; the link-unavailable card renders the same values. A sibling
  // margin replaces flex `gap`, which old browsers lack.
  // The outer element sets no `display`, so the native `hidden` attribute
  // hides it with or without a stylesheet; the script removes the attribute.
  return (
    <>
      <div
        id={NOTICE_ID}
        hidden
        suppressHydrationWarning
        style={{ position: "fixed", top: 0, right: 0, bottom: 0, left: 0, overflow: "auto", background: "#f7f4ec" }}
      >
        <div
          style={{
            display: "flex",
            minHeight: "100%",
            alignItems: "center",
            justifyContent: "center",
            padding: "32px 16px",
            boxSizing: "border-box",
          }}
        >
          <div
            style={{
              width: "100%",
              maxWidth: 448,
              boxSizing: "border-box",
              padding: 32,
              border: "1px solid #e5dfd2",
              borderRadius: 6,
              background: "#fffdf8",
              boxShadow: "rgba(23, 23, 23, 0.08) 0px 15px 35px 0px",
              textAlign: "center",
              fontFamily: '"sohne-var", Inter, -apple-system, BlinkMacSystemFont, "SF Pro Display", system-ui, sans-serif',
            }}
          >
            <h1
              style={{
                margin: 0,
                fontSize: 22,
                fontWeight: 500,
                lineHeight: 1.25,
                letterSpacing: "-0.012em",
                color: "#33312c",
              }}
            >
              {HEADING}
            </h1>
            <p style={{ margin: "12px 0 0", fontSize: 16, lineHeight: 1.55, color: "#6b655b" }}>{BODY}</p>
          </div>
        </div>
      </div>
      <script dangerouslySetInnerHTML={{ __html: UNSUPPORTED_BROWSER_SCRIPT }} />
    </>
  )
}
