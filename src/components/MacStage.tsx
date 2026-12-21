"use client";
import { useEffect, useRef, useState } from "react";

const checks = [
  ["Дисплей", "На светлом и тёмном фоне ищем пятна, засветы и битые пиксели."],
  [
    "Клавиатура и трекпад",
    "Проверяем каждую клавишу, подсветку, нажатия и жесты трекпада.",
  ],
  [
    "Аккумулятор",
    "Проверяем ёмкость и число циклов зарядки. Показываем результат до покупки.",
  ],
];
const clamp = (v: number) => Math.min(1, Math.max(0, v));
const rad = Math.PI / 180;
const distance = 3100;

// Coordinates in the local reference frame of the hinge. Both the CSS camera
// and the flat, accessible inspection buttons use this same projection.
function pose(p: number) {
  const yaw = -49 * (1 - p * p * (3 - 2 * p)),
    pitch = 75 - 9 * Math.sin(p * Math.PI) + 2 * p;
  const roll = -9 * (1 - p),
    angle = 43 + 61 * (1 - Math.pow(1 - p, 2));
  const sy = Math.sin(yaw * rad),
    cy = Math.cos(yaw * rad),
    sx = Math.sin(pitch * rad),
    cx = Math.cos(pitch * rad);
  const sr = Math.sin(roll * rad),
    cr = Math.cos(roll * rad);
  function project(x: number, y: number, lid = false) {
    const z = lid ? y * Math.sin(angle * rad) : 0;
    const d = lid ? y * Math.cos(angle * rad) : y;
    const a = x * cy - d * sy,
      b = x * sy + d * cy;
    const v = b * cx - z * sx,
      scale = distance / (distance - b * sx - z * cx);
    return [(a * cr - v * sr) * scale, (a * sr + v * cr) * scale];
  }
  const corners = [-500, 500].flatMap((x) => [
    project(x, 0),
    project(x, 685),
    project(x, 685, true),
  ]);
  const bounds = [0, 1].map((i) => {
    const values = corners.map((v) => v[i]);
    return [Math.min(...values), Math.max(...values)];
  });
  return { yaw, pitch, roll, angle, project, bounds };
}

export default function MacStage() {
  const ref = useRef<HTMLDivElement>(null);
  const [part, select] = useState(-1);
  const [opened, open] = useState(false);
  const [reduced, reduce] = useState(false);
  useEffect(() => {
    const stage = ref.current,
      track = stage.closest<HTMLElement>(".bm-track");
    const scene = stage.querySelector<HTMLElement>(".mac-camera");
    const lid = stage.querySelector<HTMLElement>(".mac-lid");
    const meter =
      stage.parentElement.querySelector<HTMLElement>(".mac-meter i");
    const reflection = stage.querySelector<HTMLElement>(".mac-reflection");
    const points = Array.from(stage.querySelectorAll<HTMLElement>(".bm-point"));
    const preference = matchMedia("(prefers-reduced-motion: reduce)");
    let width = 0,
      height = 0,
      travel = 1,
      frame = 0,
      last = 0,
      target = 0,
      current = 0,
      finished = false;
    function paint(p: number) {
      const {
        yaw,
        pitch,
        roll,
        angle,
        project,
        bounds: [[left, right], [top, bottom]],
      } = pose(p);
      const s =
        Math.min(width / (right - left), height / (bottom - top)) *
        (0.98 - 0.045 * Math.sin(p * Math.PI));
      const dx = (width - s * (right + left)) / 2,
        dy = (height - s * (top + bottom)) / 2;
      scene.style.transform = `translate3d(${dx}px,${dy}px,0) scale(${s}) perspective(${distance}px) rotateZ(${roll}deg) rotateX(${pitch}deg) rotateZ(${yaw}deg)`;
      lid.style.transform = `rotateX(${angle - 180}deg)`;
      if (meter) meter.style.transform = `scaleX(${0.05 + p * 0.95})`;
      reflection.style.transform = `translateX(${p * 180 - 90}%)`;
      const locations = [
        project(40, 350, true),
        project(-240, 222),
        project(192, 540),
      ];
      points.forEach((point, i) => {
        const [x, y] = locations[i];
        point.style.transform = `translate3d(${dx + x * s}px,${dy + y * s}px,0)`;
      });
      if (p > 0.91 !== finished) {
        finished = p > 0.91;
        open(finished);
      }
    }
    function tick(time: number) {
      const dt = Math.min(64, time - last);
      last = time;
      current += (target - current) * (1 - Math.exp(-dt / 66));
      if (Math.abs(target - current) < 0.0006) current = target;
      paint(current);
      frame = current === target ? 0 : requestAnimationFrame(tick);
    }
    function scroll() {
      const next = preference.matches ? 1 : clamp(window.scrollY / travel);
      if (next === target) return;
      target = next;
      if (!frame) {
        last = performance.now();
        frame = requestAnimationFrame(tick);
      }
    }
    function layout() {
      width = stage.clientWidth;
      height = stage.clientHeight;

      travel = Math.max(
        1,
        track.getBoundingClientRect().top +
          window.scrollY +
          track.offsetHeight -
          track.firstElementChild.clientHeight,
      );
      reduce(preference.matches);
      current = target = preference.matches
        ? 1
        : clamp(window.scrollY / travel);
      paint(current);
      stage.dataset.ready = "true";
    }
    layout();
    const observer = new ResizeObserver(layout);
    observer.observe(track);
    observer.observe(stage);
    preference.addEventListener("change", layout);
    window.addEventListener("scroll", scroll, { passive: true });
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
      preference.removeEventListener("change", layout);
      window.removeEventListener("scroll", scroll);
    };
  }, []);
  function move() {
    const track = ref.current.closest<HTMLElement>(".bm-track");
    const distance = track.offsetHeight - track.firstElementChild.clientHeight;
    window.scrollTo({
      top: opened
        ? 0
        : window.scrollY + track.getBoundingClientRect().top + distance,
      behavior: "smooth",
    });
  }
  return (
    <div
      className="mac-container"
      onKeyDown={(e) => {
        if (e.key === "Escape") select(-1);
      }}
    >
      <div className="mac-stage" ref={ref}>
        <div aria-hidden="true" className="mac-camera">
          <div className="mac-deck" />
          <div className="mac-front">
            <i />
          </div>
          <div className="mac-side">
            <i />
            <i />
            <i />
            <i />
          </div>
          <div className="mac-lid">
            <div className="mac-screen">
              <div className="mac-reflection" />
              <i />
            </div>
          </div>
        </div>
        {checks.map(([name], i) => (
          <button
            key={i}
            className={"bm-point bm-p" + i}
            aria-expanded={part === i}
            aria-label={"Проверка — " + name}
            onClick={() => select(i === part ? -1 : i)}
          >
            <svg
              width="20"
              height="20"
              viewBox="0 0 20 20"
              fill="none"
              stroke="currentColor"
            >
              <path d="M4 10h12m-6-6v12" />
            </svg>
          </button>
        ))}
        {part >= 0 && (
          <div className="bm-note" key={part} role="status">
            <button onClick={() => select(-1)} aria-label="Закрыть">
              ×
            </button>
            <b>{checks[part][0]}</b>
            <p>{checks[part][1]}</p>
          </div>
        )}
      </div>
      <div className="bm-tools">
        {!reduced && (
          <button onClick={move}>
            <span className="mac-meter" aria-hidden="true">
              <i />
            </span>
            {opened ? "В начало ↑" : "Открыть MacBook ↓"}
          </button>
        )}
        <button
          onClick={() => select(part === checks.length - 1 ? -1 : part + 1)}
        >
          {part < 0
            ? "Что проверяем"
            : part === checks.length - 1
              ? "Закрыть"
              : "Далее · " + (part + 1) + " / " + checks.length}
          <span aria-hidden="true">
            {part < 0 ? "↗" : part === checks.length - 1 ? "×" : "→"}
          </span>
        </button>
      </div>
    </div>
  );
}
