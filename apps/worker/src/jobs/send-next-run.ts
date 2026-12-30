import { PROCESS_PROMPT_QUEUE, PROMPT_JOB_OPTIONS, promptSingletonKey } from "@workspace/lib/queues/prompt-jobs";
import type { PgBoss } from "pg-boss";

type Boss = Pick<PgBoss, "send" | "findJobs">;

/**
 * Queues a prompt's next cycle. pg-boss refuses a singleton job whose slot is still held by any job with the same
 * key, completed ones included, and slots of different lengths can start at the same instant — so a reschedule can
 * be refused while nothing is queued, leaving the prompt to wait for maintenance. When that happens and no job is
 * queued for the prompt, the cycle is sent again without a slot; the key stays so lookups by key still find it.
 */
export async function sendNextRun(
	boss: Boss,
	promptId: string,
	data: { promptId: string; consecutiveFailures: number },
	startAfterSeconds: number,
): Promise<string | null> {
	const singletonKey = promptSingletonKey(promptId);
	const options = { singletonKey, startAfter: startAfterSeconds, ...PROMPT_JOB_OPTIONS };
	const id = await boss.send(PROCESS_PROMPT_QUEUE, data, { ...options, singletonSeconds: startAfterSeconds });
	if (id) return id;
	const queued = await boss.findJobs(PROCESS_PROMPT_QUEUE, { key: singletonKey, queued: true });
	if (queued.length > 0) return null;
	return boss.send(PROCESS_PROMPT_QUEUE, data, options);
}
