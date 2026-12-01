// Floating 3D AI Neural Brain & Particle Field (Three.js + Canvas 2D Fallback)

(function () {
    "use strict";

    function createNeuralGraph() {
        const nodes = [];
        const edges = [];

        // Create two symmetrical cerebral lobes with organic harmonic modulation
        const lobes = [-1, 1];
        lobes.forEach((side) => {
            const pointsPerLobe = 34;
            for (let i = 0; i < pointsPerLobe; i++) {
                // Fibonacci-like distribution on a half-ellipsoid
                const t = (i + 0.5) / pointsPerLobe;
                const phi = Math.acos(1 - 1.72 * t);
                const theta = Math.PI * (1 + Math.sqrt(5)) * i * 0.72 + (side > 0 ? 0.35 : -0.35);

                const sx = Math.abs(Math.sin(phi) * Math.cos(theta)) * 0.62 + 0.08;
                const sy = Math.cos(phi) * 0.74;
                const sz = Math.sin(phi) * Math.sin(theta) * 0.98;

                // Subtle cortical furrow undulation
                const ripple = 1 + 0.09 * Math.sin(phi * 5 + theta * 3);
                nodes.push({
                    x: side * sx * ripple,
                    y: sy * ripple,
                    z: sz * ripple,
                    side,
                    pulseOffset: (i * 0.37) + (side > 0 ? 1.2 : 0),
                });
            }
        });

        // Connect nearby intra-lobe nodes & corpus callosum bridges
        for (let i = 0; i < nodes.length; i++) {
            for (let j = i + 1; j < nodes.length; j++) {
                const dx = nodes[i].x - nodes[j].x;
                const dy = nodes[i].y - nodes[j].y;
                const dz = nodes[i].z - nodes[j].z;
                const dist = Math.sqrt(dx * dx + dy * dy + dz * dz);
                const maxDist = nodes[i].side === nodes[j].side ? 0.56 : 0.44;
                if (dist < maxDist) {
                    edges.push([i, j]);
                }
            }
        }
        return { nodes, edges };
    }

    function initThreeBrain(container, graph, reducedMotion) {
        if (!window.THREE) return false;
        const THREE = window.THREE;

        let renderer;
        try {
            renderer = new THREE.WebGLRenderer({
                alpha: true,
                antialias: true,
                powerPreference: "high-performance",
            });
        } catch (err) {
            return false;
        }

        const scene = new THREE.Scene();
        const width = Math.max(container.clientWidth || 260, 120);
        const height = Math.max(container.clientHeight || 220, 120);

        const camera = new THREE.PerspectiveCamera(42, width / height, 0.1, 100);
        camera.position.set(0, 0.12, 3.6);

        renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
        renderer.setSize(width, height, false);
        renderer.domElement.style.width = "100%";
        renderer.domElement.style.height = "100%";
        renderer.domElement.style.display = "block";
        container.innerHTML = "";
        container.appendChild(renderer.domElement);

        const brainGroup = new THREE.Group();
        scene.add(brainGroup);

        // Build sculpted translucent twin hemispheres
        function buildHemisphere(side) {
            const geom = new THREE.IcosahedronGeometry(0.66, 3);
            const pos = geom.attributes.position;
            for (let i = 0; i < pos.count; i++) {
                let x = pos.getX(i);
                const y = pos.getY(i) * 0.94;
                const z = pos.getZ(i) * 1.32;

                // Flatten medial fissure facing x = 0 and elongate front-to-back along Z
                if (side < 0 && x > 0) x *= 0.16;
                if (side > 0 && x < 0) x *= 0.16;

                const fold = 1 + 0.08 * Math.sin(x * 7.5 + y * 6.0) * Math.cos(z * 6.5);
                pos.setXYZ(i, (x * fold) + side * 0.24, y * fold, z * fold);
            }
            geom.computeVertexNormals();
            return geom;
        }

        const outerMat = new THREE.MeshBasicMaterial({
            color: 0x38bdf8,
            wireframe: true,
            transparent: true,
            opacity: 0.34,
        });
        const coreMat = new THREE.MeshBasicMaterial({
            color: 0x7c3aed,
            transparent: true,
            opacity: 0.22,
        });

        [-1, 1].forEach((side) => {
            const geo = buildHemisphere(side);
            brainGroup.add(new THREE.Mesh(geo, coreMat));
            brainGroup.add(new THREE.Mesh(geo, outerMat));
        });

        // Synaptic edge lines
        const linePositions = new Float32Array(graph.edges.length * 6);
        graph.edges.forEach(([aIdx, bIdx], idx) => {
            const a = graph.nodes[aIdx];
            const b = graph.nodes[bIdx];
            const offset = idx * 6;
            linePositions[offset] = a.x;
            linePositions[offset + 1] = a.y;
            linePositions[offset + 2] = a.z;
            linePositions[offset + 3] = b.x;
            linePositions[offset + 4] = b.y;
            linePositions[offset + 5] = b.z;
        });
        const lineGeom = new THREE.BufferGeometry();
        lineGeom.setAttribute("position", new THREE.BufferAttribute(linePositions, 3));
        const lineMat = new THREE.LineBasicMaterial({
            color: 0xa78bfa,
            transparent: true,
            opacity: 0.52,
        });
        brainGroup.add(new THREE.LineSegments(lineGeom, lineMat));

        // Glowing synaptic nodes
        const nodePositions = new Float32Array(graph.nodes.length * 3);
        const nodeColors = new Float32Array(graph.nodes.length * 3);
        const cCyan = new THREE.Color(0x38bdf8);
        const cViolet = new THREE.Color(0xc084fc);
        graph.nodes.forEach((n, idx) => {
            nodePositions[idx * 3] = n.x;
            nodePositions[idx * 3 + 1] = n.y;
            nodePositions[idx * 3 + 2] = n.z;
            const col = idx % 2 === 0 ? cCyan : cViolet;
            nodeColors[idx * 3] = col.r;
            nodeColors[idx * 3 + 1] = col.g;
            nodeColors[idx * 3 + 2] = col.b;
        });
        const nodeGeom = new THREE.BufferGeometry();
        nodeGeom.setAttribute("position", new THREE.BufferAttribute(nodePositions, 3));
        nodeGeom.setAttribute("color", new THREE.BufferAttribute(nodeColors, 3));
        const nodeMat = new THREE.PointsMaterial({
            size: 0.085,
            vertexColors: true,
            transparent: true,
            opacity: 0.92,
            blending: THREE.AdditiveBlending,
            depthWrite: false,
        });
        brainGroup.add(new THREE.Points(nodeGeom, nodeMat));

        // Ambient floating orbital particles
        const particleCount = 85;
        const pPositions = new Float32Array(particleCount * 3);
        const pMeta = [];
        for (let i = 0; i < particleCount; i++) {
            const radius = 1.25 + (i % 7) * 0.14;
            const angle = (i / particleCount) * Math.PI * 2;
            const y = ((i % 11) - 5) * 0.22;
            pMeta.push({ radius, angle, y, speed: 0.15 + (i % 5) * 0.05 });
            pPositions[i * 3] = Math.cos(angle) * radius;
            pPositions[i * 3 + 1] = y;
            pPositions[i * 3 + 2] = Math.sin(angle) * radius;
        }
        const pGeom = new THREE.BufferGeometry();
        pGeom.setAttribute("position", new THREE.BufferAttribute(pPositions, 3));
        const pMat = new THREE.PointsMaterial({
            color: 0x7dd3fc,
            size: 0.045,
            transparent: true,
            opacity: 0.65,
            blending: THREE.AdditiveBlending,
            depthWrite: false,
        });
        const particles = new THREE.Points(pGeom, pMat);
        scene.add(particles);

        // Pointer interaction (subtle & smooth)
        let targetRotX = 0.12;
        let targetRotY = -0.35;
        container.addEventListener("pointermove", (e) => {
            if (reducedMotion) return;
            const rect = container.getBoundingClientRect();
            const nx = ((e.clientX - rect.left) / rect.width) - 0.5;
            const ny = ((e.clientY - rect.top) / rect.height) - 0.5;
            targetRotY = nx * 0.75;
            targetRotX = ny * 0.45 + 0.1;
        });

        let isVisible = true;
        if ("IntersectionObserver" in window) {
            const visObs = new IntersectionObserver((entries) => {
                isVisible = entries[0] ? entries[0].isIntersecting : true;
            });
            visObs.observe(container);
        }

        if ("ResizeObserver" in window) {
            const ro = new ResizeObserver(() => {
                const w = Math.max(container.clientWidth || 260, 120);
                const h = Math.max(container.clientHeight || 220, 120);
                camera.aspect = w / h;
                camera.updateProjectionMatrix();
                renderer.setSize(w, h, false);
            });
            ro.observe(container);
        }

        const startTime = performance.now();
        let rafId = null;
        function renderFrame(now) {
            rafId = null;
            if (isVisible && !document.hidden) {
                const t = (now - startTime) * 0.001;
                if (!reducedMotion) {
                    brainGroup.rotation.y += (targetRotY + t * 0.34 - brainGroup.rotation.y) * 0.045;
                    brainGroup.rotation.x += (targetRotX - brainGroup.rotation.x) * 0.05;
                    brainGroup.position.y = Math.sin(t * 1.4) * 0.075;

                    const posAttr = pGeom.attributes.position;
                    for (let i = 0; i < particleCount; i++) {
                        const m = pMeta[i];
                        const a = m.angle + t * m.speed;
                        posAttr.setXYZ(
                            i,
                            Math.cos(a) * m.radius,
                            m.y + Math.sin(t * 0.9 + i) * 0.08,
                            Math.sin(a) * m.radius
                        );
                    }
                    posAttr.needsUpdate = true;
                } else {
                    brainGroup.rotation.y = -0.35;
                    brainGroup.rotation.x = 0.12;
                }
                renderer.render(scene, camera);
            }
            if (!reducedMotion && !document.hidden) {
                rafId = requestAnimationFrame(renderFrame);
            }
        }

        if (!reducedMotion) {
            document.addEventListener("visibilitychange", () => {
                if (!document.hidden && !rafId) {
                    rafId = requestAnimationFrame(renderFrame);
                }
            });
        }

        renderer.render(scene, camera);
        if (!reducedMotion) {
            rafId = requestAnimationFrame(renderFrame);
        }
        return true;
    }

    function initCanvas2DFallback(container, graph, reducedMotion) {
        const canvas = document.createElement("canvas");
        canvas.style.width = "100%";
        canvas.style.height = "100%";
        canvas.style.display = "block";
        container.innerHTML = "";
        container.appendChild(canvas);

        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        const particles = Array.from({ length: 38 }, (_, i) => ({
            angle: (i / 38) * Math.PI * 2,
            radius: 1.25 + (i % 5) * 0.18,
            y: ((i % 7) - 3) * 0.25,
            speed: 0.22 + (i % 4) * 0.06,
        }));

        function resize() {
            const dpr = Math.min(window.devicePixelRatio || 1, 2);
            const w = Math.max(container.clientWidth || 240, 120);
            const h = Math.max(container.clientHeight || 200, 120);
            canvas.width = w * dpr;
            canvas.height = h * dpr;
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }
        resize();
        if ("ResizeObserver" in window) {
            new ResizeObserver(resize).observe(container);
        }

        const startTime = performance.now();
        function project(pt, rotY, rotX, cx, cy, scale) {
            const cosY = Math.cos(rotY);
            const sinY = Math.sin(rotY);
            const cosX = Math.cos(rotX);
            const sinX = Math.sin(rotX);
            const x1 = pt.x * cosY - pt.z * sinY;
            const z1 = pt.x * sinY + pt.z * cosY;
            const y2 = pt.y * cosX - z1 * sinX;
            const z2 = pt.y * sinX + z1 * cosX;
            const persp = 3.2 / (3.2 - z2);
            return {
                sx: cx + x1 * scale * persp,
                sy: cy - y2 * scale * persp,
                depth: z2,
                scale: persp,
            };
        }

        function draw(now) {
            const t = (now - startTime) * 0.001;
            const w = container.clientWidth || 240;
            const h = container.clientHeight || 200;
            const cx = w / 2;
            const cy = h / 2 + (reducedMotion ? 0 : Math.sin(t * 1.4) * 5);
            const scale = Math.min(w, h) * 0.34;
            const rotY = reducedMotion ? -0.35 : t * 0.42;
            const rotX = 0.18;

            ctx.clearRect(0, 0, w, h);

            // Soft central nebula glow
            const glow = ctx.createRadialGradient(cx, cy, 4, cx, cy, scale * 1.35);
            glow.addColorStop(0, "rgba(139, 92, 246, 0.32)");
            glow.addColorStop(0.55, "rgba(56, 189, 248, 0.14)");
            glow.addColorStop(1, "rgba(15, 23, 42, 0)");
            ctx.fillStyle = glow;
            ctx.fillRect(0, 0, w, h);

            const projected = graph.nodes.map((n) => project(n, rotY, rotX, cx, cy, scale));

            // Edges
            ctx.lineWidth = 0.9;
            graph.edges.forEach(([i, j]) => {
                const a = projected[i];
                const b = projected[j];
                const alpha = Math.max(0.08, Math.min(0.45, ((a.depth + b.depth) * 0.5 + 1.1) * 0.22));
                ctx.strokeStyle = `rgba(167, 139, 250, ${alpha.toFixed(2)})`;
                ctx.beginPath();
                ctx.moveTo(a.sx, a.sy);
                ctx.lineTo(b.sx, b.sy);
                ctx.stroke();
            });

            // Orbiting particles
            particles.forEach((p, idx) => {
                const ang = p.angle + (reducedMotion ? 0 : t * p.speed);
                const pt = { x: Math.cos(ang) * p.radius, y: p.y, z: Math.sin(ang) * p.radius };
                const pr = project(pt, 0, rotX, cx, cy, scale);
                ctx.fillStyle = idx % 2 === 0 ? "rgba(56, 189, 248, 0.55)" : "rgba(192, 132, 252, 0.5)";
                ctx.beginPath();
                ctx.arc(pr.sx, pr.sy, 1.5 * pr.scale, 0, Math.PI * 2);
                ctx.fill();
            });

            // Nodes
            projected.forEach((p, idx) => {
                const pulse = reducedMotion ? 1 : (0.85 + 0.3 * Math.sin(t * 2.5 + idx));
                const radius = Math.max(1.5, 2.3 * p.scale * pulse);
                ctx.fillStyle = idx % 2 === 0 ? "rgba(56, 189, 248, 0.9)" : "rgba(192, 132, 252, 0.9)";
                ctx.beginPath();
                ctx.arc(p.sx, p.sy, radius, 0, Math.PI * 2);
                ctx.fill();
            });

            if (!reducedMotion) {
                requestAnimationFrame(draw);
            }
        }

        requestAnimationFrame(draw);
    }

    window.initAiBrainScenes = function () {
        const stages = document.querySelectorAll("[data-ai-brain-stage]");
        if (!stages.length) return;
        const reducedMotion = window.matchMedia &&
            window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        const graph = createNeuralGraph();

        stages.forEach((stage) => {
            if (stage.dataset.brainInitialized === "true") return;
            stage.dataset.brainInitialized = "true";
            if (!initThreeBrain(stage, graph, reducedMotion)) {
                initCanvas2DFallback(stage, graph, reducedMotion);
            }
        });
    };

    document.addEventListener("DOMContentLoaded", () => {
        window.initAiBrainScenes();
    });
})();
