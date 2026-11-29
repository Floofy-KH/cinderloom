export {};

type AssetManifest = { assets?: Record<string, { path?: string }> };

const canvas = document.querySelector<HTMLCanvasElement>("#game");
const context = canvas?.getContext("2d");
if (!canvas || !context) throw new Error("Fixture canvas is unavailable");

const requestedAssets = ["player.courier.idle", "enemy.drone.idle", "environment.arena.floor"];
let manifest: AssetManifest = {};
try {
  manifest = await fetch("./assets/manifest.json").then(async (response) => {
    if (!response.ok) throw new Error(`manifest request failed: ${response.status}`);
    return response.json() as Promise<AssetManifest>;
  });
} catch {
  // An absent manifest means every referenced asset is missing.
}

context.fillStyle = "#1b2a40";
context.fillRect(0, 0, canvas.width, canvas.height);
for (const [index, id] of requestedAssets.entries()) {
  const x = 42 + index * 145;
  const asset = manifest.assets?.[id];
  if (asset?.path) {
    context.fillStyle = "#f3c879";
    context.fillRect(x + 18, 100, 64, 64);
    context.fillStyle = "#101a2b";
    context.fillText("asset", x + 37, 136);
  } else {
    context.strokeStyle = "#e58c70";
    context.setLineDash([6, 4]);
    context.strokeRect(x + 8, 90, 84, 84);
    context.setLineDash([]);
    context.fillStyle = "#f3c879";
    context.textAlign = "center";
    context.font = "11px monospace";
    context.fillText("MISSING", x + 50, 121);
    context.fillText(id, x + 50, 143);
  }
}
