// The loops that every wait film shares.
import { c } from "./clock.mjs"

export const baseCss = `.wf{display:block;width:100%;height:auto}
.wf-text{font:600 13px var(--font-hanken-grotesk,"Hanken Grotesk"),system-ui,sans-serif;font-variant-numeric:tabular-nums;fill:${c.ink}}
.wf-o{transform-box:fill-box;transform-origin:50% 100%}
.wf-cloud-a{animation:wf-cloud 47s linear infinite}.wf-cloud-b{animation:wf-cloud 71s linear -30s infinite}
.wf-flake{animation:wf-flake 6s linear infinite}.wf-spin{transform-box:fill-box;transform-origin:50% 100%;animation:wf-spin 4s linear infinite}
.wf-rays{animation:wf-spin 24s linear infinite}
.wf-truck{animation:wf-truck 11s linear infinite}.wf-roll{animation:wf-roll 6s linear infinite}
.wf-twinkle{animation:wf-twinkle 1.7s ease-in-out infinite alternate}.wf-blink{animation:wf-blink 1.3s steps(1) infinite}
.wf-leg-a{transform-origin:-2px -13px;animation:wf-step .56s ease-in-out infinite alternate}
.wf-leg-b{transform-origin:2px -13px;animation:wf-step .56s ease-in-out infinite alternate-reverse}
.wf-swing{transform-origin:0 -25px;animation:wf-swing .56s ease-in-out infinite alternate}
.wf-bob{animation:wf-bob .28s ease-in-out infinite alternate}
.wf-wag{transform-origin:0 -25px;animation:wf-wag .42s ease-in-out infinite alternate}
.wf-wag2{transform-origin:-1px -25px;animation:wf-wag .42s ease-in-out infinite alternate}
.wf-type{transform-origin:-1px -24.5px;animation:wf-type .34s ease-in-out infinite alternate}
.wf-eat{transform-origin:-1px -24.5px;transform:rotate(20deg);animation:wf-eat 3.4s ease-in-out infinite}
.wf-nod{transform-origin:-1.5px -31px;animation:wf-nod 5.3s ease-in-out infinite}
.wf-look{animation:wf-look 3.1s ease-in-out infinite}
.wf-ln{transform-box:fill-box;transform-origin:0 50%;animation:wf-ln 5s steps(7) infinite}
.wf-sway{animation:wf-sway 6.1s ease-in-out infinite alternate}
.wf-swing2{transform-box:fill-box;transform-origin:50% 0;animation:wf-sway 2.3s ease-in-out infinite alternate}
.wf-float{animation:wf-float 2.6s ease-in-out infinite alternate}
.wf-ring{animation:wf-ring 2.6s linear infinite}
.wf-steam{opacity:0;animation:wf-steam 3.7s ease-out infinite}
.wf-fly{transform-box:fill-box;transform-origin:50% 50%;animation:wf-fly 1.3s ease-in-out infinite}
.wf-flame{transform-box:fill-box;transform-origin:50% 100%;animation:wf-flame .5s ease-in-out infinite alternate}
.wf-confetti{transform-box:fill-box;transform-origin:50% 50%;animation:wf-confetti 3s linear infinite}
.wf-ha{opacity:0;animation:wf-ha 3.4s ease-out infinite}
@keyframes wf-cloud{from{transform:translateX(-60px)}to{transform:translateX(680px)}}
@keyframes wf-flake{from{transform:translate(0,0)}to{transform:translate(var(--wf-drift),var(--wf-fall))}}
@keyframes wf-spin{to{transform:rotate(360deg)}}
@keyframes wf-truck{from{transform:translateX(-60px)}to{transform:translateX(660px)}}
@keyframes wf-roll{from{transform:translateX(0)}to{transform:translateX(120px)}}
@keyframes wf-twinkle{from{opacity:.25}to{opacity:1}}
@keyframes wf-blink{0%{opacity:1}50%{opacity:.15}}
@keyframes wf-step{from{transform:rotate(26deg)}to{transform:rotate(-26deg)}}
@keyframes wf-swing{from{transform:rotate(-20deg)}to{transform:rotate(20deg)}}
@keyframes wf-bob{from{transform:translateY(0)}to{transform:translateY(-1.1px)}}
@keyframes wf-wag{from{transform:rotate(-14deg)}to{transform:rotate(14deg)}}
@keyframes wf-type{from{transform:rotate(-3deg)}to{transform:rotate(4deg)}}
@keyframes wf-eat{0%,40%,100%{transform:rotate(20deg)}55%,75%{transform:rotate(-34deg)}}
@keyframes wf-nod{0%,68%,100%{transform:rotate(0)}78%,88%{transform:rotate(8deg)}}
@keyframes wf-look{0%,35%,100%{transform:translateX(0)}48%,88%{transform:translateX(-5px)}}
@keyframes wf-ln{from{transform:scaleX(.12)}to{transform:scaleX(1)}}
@keyframes wf-sway{from{transform:rotate(-4deg)}to{transform:rotate(4deg)}}
@keyframes wf-float{from{transform:translateY(0)}to{transform:translateY(-7px)}}
@keyframes wf-ring{0%,40%,100%{transform:rotate(0)}45%,55%,65%,75%{transform:rotate(-13deg)}50%,60%,70%{transform:rotate(13deg)}}
@keyframes wf-steam{0%{opacity:0;transform:translateY(3px)}35%{opacity:.9}100%{opacity:0;transform:translateY(-7px)}}
@keyframes wf-fly{0%{transform:translate(0,0) rotate(0);opacity:0}12%{opacity:1}50%{transform:translate(30px,-22px) rotate(160deg)}88%{opacity:1}100%{transform:translate(60px,8px) rotate(360deg);opacity:0}}
@keyframes wf-flame{from{transform:scale(.8,.8)}to{transform:scale(1.1,1.5)}}
@keyframes wf-confetti{from{transform:translate(0,0) rotate(0)}to{transform:translate(var(--wf-drift),350px) rotate(540deg)}}
@keyframes wf-ha{0%,60%{opacity:0;transform:translateY(4px)}70%{opacity:1}100%{opacity:0;transform:translateY(-8px)}}`
