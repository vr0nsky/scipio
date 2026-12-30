import { describe, expect, it, vi } from "vitest";
import { sendNextRun } from "./send-next-run";

const PROMPT = "11111111-1111-1111-1111-111111111111";
const DATA = { promptId: PROMPT, consecutiveFailures: 0 };

function fakeBoss({ firstSend, queued }: { firstSend: string | null; queued: unknown[] }) {
	const send = vi.fn().mockResolvedValueOnce(firstSend).mockResolvedValue("fallback-id");
	const findJobs = vi.fn().mockResolvedValue(queued);
	return { send, findJobs } as unknown as Parameters<typeof sendNextRun>[0] & {
		send: typeof send;
		findJobs: typeof findJobs;
	};
}

describe("sendNextRun", () => {
	it("queues the next cycle in its singleton slot when pg-boss accepts it", async () => {
		const boss = fakeBoss({ firstSend: "job-1", queued: [] });
		await expect(sendNextRun(boss, PROMPT, DATA, 3600)).resolves.toBe("job-1");
		expect(boss.send).toHaveBeenCalledTimes(1);
		expect(boss.send.mock.calls[0]?.[2]).toMatchObject({ startAfter: 3600, singletonSeconds: 3600 });
	});

	it("still queues the next cycle when its slot was refused and nothing is queued", async () => {
		const boss = fakeBoss({ firstSend: null, queued: [] });
		await expect(sendNextRun(boss, PROMPT, DATA, 604800)).resolves.toBe("fallback-id");
		const retry = boss.send.mock.calls[1]?.[2];
		expect(retry).toMatchObject({ startAfter: 604800, singletonKey: `prompt-${PROMPT}` });
		expect(retry).not.toHaveProperty("singletonSeconds");
	});

	it("doesn't queue a second cycle when one is already waiting", async () => {
		const boss = fakeBoss({ firstSend: null, queued: [{ id: "waiting" }] });
		await expect(sendNextRun(boss, PROMPT, DATA, 86400)).resolves.toBeNull();
		expect(boss.send).toHaveBeenCalledTimes(1);
	});
});
