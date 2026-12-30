// Keeps the Deck from going to sleep while it's a controller. The controller is grabbed, so
// Steam never sees any input and its sleep timer runs out mid game. Blocking sleep at the
// system level isn't enough: Steam then gets stuck on its sleep animation. So the sleep
// timers are set to "never" while connected and put back afterwards.
//
// The timers are fields of the settings Steam hands out with RegisterForSettingsArrayChanges
// and takes with SetSetting, in seconds. 0 means never. The screensaver has its own.
// The daemon also asks Steam to stay awake (see sdcd/inhibit.py).

const SUSPEND = [24003, 24004]; // on battery, plugged in
const SCREENSAVER = [24008, 24009];
const FIELDS = [...SUSPEND, ...SCREENSAVER];
// The user's own timers while we hold them at 0, so a crash or a restart doesn't leave the
// Deck never sleeping.
const BACKUP_KEY = "deck-as-controller.sleepTimers";

type Timers = Record<number, number>; // field -> seconds

function varint(n: number): number[] {
    const out = [];
    do {
        let b = n & 0x7f;
        n = Math.floor(n / 128);
        if (n) b |= 0x80;
        out.push(b);
    } while (n);
    return out;
}

// The timers Steam reports. Older clients have no screensaver ones.
function readTimers(): Promise<Timers> {
    return new Promise((resolve) => {
        // Steam may call back before Register returns, so don't touch the handle in there.
        let done = false;
        const found: Timers = {};
        const finish = () => {
            if (done) return;
            done = true;
            setTimeout(() => handle.unregister(), 0);
            resolve(found);
        };
        setTimeout(finish, 3000);
        const handle = SteamClient.Settings.RegisterForSettingsArrayChanges((buf) => {
            if (done) return;
            const b = new Uint8Array(buf);
            let i = 0;
            const read = () => {
                let r = 0, shift = 0, x;
                do {
                    x = b[i++];
                    r += (x & 0x7f) * 2 ** shift;
                    shift += 7;
                } while (x & 0x80);
                return r;
            };
            while (i < b.length) {
                const key = read(), field = Math.floor(key / 8), wire = key % 8;
                if (wire === 0) {
                    const v = read();
                    if (FIELDS.includes(field)) found[field] = v;
                } else if (wire === 1) i += 8;
                else if (wire === 2) {
                    const len = read();  // not i += read(): that adds to i from before the read
                    i += len;
                }
                else if (wire === 5) i += 4;
                else break;
            }
            if (FIELDS.every((f) => f in found)) finish(); // else wait for more until the timeout
        });
    });
}

async function writeTimers(t: Timers) {
    const bytes = Object.entries(t).flatMap(([f, v]) => [...varint(Number(f) << 3), ...varint(v)]);
    await SteamClient.Settings.SetSetting(btoa(String.fromCharCode(...bytes)));
}

function loadBackup(): Timers | null {
    try {
        const b = JSON.parse(localStorage.getItem(BACKUP_KEY) || "null");
        // Saved by 0.6.8 or older, which only had the suspend timers.
        return b && "battery" in b ? { [SUSPEND[0]]: b.battery, [SUSPEND[1]]: b.plugged } : b;
    } catch {
        return null;
    }
}

let busy = Promise.resolve();

// Hold the sleep timers at "never" (on) or give the user's back (off). Safe to call often.
export function keepAwake(on: boolean) {
    busy = busy.then(async () => {
        const backup = loadBackup();
        if (on && !backup) {
            const timers = await readTimers();
            if (!SUSPEND.every((f) => f in timers)) {
                console.warn("Deck as Controller: Steam didn't report its sleep timers", timers);
            }
            const running = Object.entries(timers).filter(([, v]) => v > 0);
            if (!running.length) return;
            localStorage.setItem(BACKUP_KEY, JSON.stringify(Object.fromEntries(running)));
            await writeTimers(Object.fromEntries(running.map(([f]) => [f, 0])));
        } else if (!on && backup) {
            await writeTimers(backup);
            localStorage.removeItem(BACKUP_KEY);
        }
    }).catch((e) => console.error("Deck as Controller: sleep timers", e));
}
