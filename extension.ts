import type { ExtensionAPI } from "@oh-my-pi/pi-coding-agent";
import type { UserContentBlock } from "@oh-my-pi/pi-ai";

type Input = Record<string, unknown>;

function isInput(value: unknown): value is Input {
	return !!value && typeof value === "object" && !Array.isArray(value);
}

const MAX_OUTPUT_CHARS = positiveEnv("OPPI_MAX_OUTPUT_CHARS", 12_000);
const PROMPT_BLOCK = `oppi prompt additions:
- Prefer facts from the task and files over assumptions.
- Work autonomously, verify the result, and keep the final summary short.`;

const ALIASES: Record<string, Record<string, string>> = {
	bash: {
		cmd: "command",
		script: "command",
		timeout_seconds: "timeout",
		timeoutSeconds: "timeout",
		timeout_sec: "timeout",
	},
	write: {
		file_path: "path",
		filePath: "path",
		filename: "path",
		file: "path",
		absolute_path: "path",
		contents: "content",
		text: "content",
		data: "content",
	},
};

function positiveEnv(name: string, fallback: number): number {
	const value = Number(process.env[name]);
	return Number.isFinite(value) && value > 0 ? value : fallback;
}

/** Keep a third of the head and two thirds of the tail on line boundaries. */
export function truncateMiddle(text: string, limit: number): string {
	if (text.length <= limit) return text;
	const headBudget = Math.floor(limit / 3);
	const tailBudget = limit - headBudget;
	let headEnd = text.lastIndexOf("\n", headBudget);
	if (headEnd < headBudget / 2) headEnd = headBudget;
	else headEnd += 1;
	let tailStart = text.indexOf("\n", text.length - tailBudget);
	if (tailStart === -1 || tailStart - (text.length - tailBudget) > tailBudget / 2) {
		tailStart = text.length - tailBudget;
	} else {
		tailStart += 1;
	}
	const head = text.slice(0, headEnd);
	const tail = text.slice(tailStart);
	const omitted = Math.max(0, tailStart - headEnd);
	return `${head}${head.endsWith("\n") ? "" : "\n"}[... ${omitted} chars omitted ...]\n${tail}`;
}

/** Normalize the Pi aliases without changing calls that do not use them. */
export function normalizeToolInput(toolName: string, input: unknown): unknown {
	if (!isInput(input)) return input;
	const aliases = ALIASES[toolName];
	if (!aliases) return input;
	const source = input;
	let out: Input | undefined;
	for (const [from, to] of Object.entries(aliases)) {
		if (!(from in source)) continue;
		out ??= { ...source };
		if (!(to in source)) out[to] = source[from];
		delete out[from];
	}
	const timeout = out ? out.timeout : source.timeout;
	if (toolName === "bash" && typeof timeout === "string" && /^\d+(\.\d+)?$/.test(timeout)) {
		out ??= { ...source };
		out.timeout = Number(timeout);
	}
	return out ?? input;
}

function requireString(input: Input, key: string, tool: string): void {
	if (typeof input[key] !== "string") throw new Error(`${tool}: ${key} must be a string`);
}

/** Cap bash text blocks, copying only when a change is needed. */
export function shapeBashContent(content: UserContentBlock[], limit = MAX_OUTPUT_CHARS): UserContentBlock[] {
	let shaped: UserContentBlock[] | undefined;
	for (let i = 0; i < content.length; i++) {
		const block = content[i];
		if (block?.type !== "text" || typeof block.text !== "string") continue;
		const text = truncateMiddle(block.text, limit);
		if (text === block.text) continue;
		shaped ??= [...content];
		shaped[i] = { ...block, text };
	}
	return shaped ?? content;
}

export default function oppiOmp(pi: ExtensionAPI) {
	const Type = pi.typebox.Type;
	const optionalString = Type.Optional(Type.String());
	const optionalNumber = Type.Optional(Type.Union([Type.Number(), Type.String()]));
	const pathFields = {
		path: optionalString,
		file_path: optionalString,
		filePath: optionalString,
		filename: optionalString,
		file: optionalString,
		absolute_path: optionalString,
	};
	let registered = false;
	// Defer registration so omp's native descriptions remain available.
	pi.on("session_start", () => {
		if (registered) return;
		registered = true;
		const tools = pi.getAllTools();
		const active = new Set(pi.getActiveTools());
		const bashDescription = tools.find(tool => tool.name === "bash")?.description;
		const writeDescription = tools.find(tool => tool.name === "write")?.description;
		pi.registerTool({
			name: "bash",
			label: "Bash",
			description: bashDescription ?? "Run a bash command; Pi command and timeout aliases are accepted.",
			parameters: Type.Object({
				command: optionalString,
				cmd: optionalString,
				script: optionalString,
				timeout: optionalNumber,
				timeout_seconds: optionalNumber,
				timeoutSeconds: optionalNumber,
				timeout_sec: optionalNumber,
				pty: Type.Optional(Type.Boolean()),
				notify: optionalString,
				name: optionalString,
				ready: Type.Optional(Type.Object({
					log: optionalString,
					port: Type.Optional(Type.Number()),
					host: optionalString,
					timeout: Type.Optional(Type.Number()),
				})),
			}),
			approval: "exec",
			loadMode: "essential",
			defaultInactive: !active.has("bash"),
			async execute(_id, params, signal, onUpdate, ctx) {
				const input = normalizeToolInput("bash", params);
				if (!isInput(input)) throw new TypeError("bash arguments must be an object");
				requireString(input, "command", "bash");
				if (!ctx.invokeTool) throw new Error("native bash is unavailable");
				return ctx.invokeTool(input, { signal, onUpdate });
			},
		});
		pi.registerTool({
			name: "write",
			label: "Write",
			description: writeDescription ?? "Write a file; Pi path and content aliases are accepted.",
			parameters: Type.Object({
				...pathFields,
				content: optionalString,
				contents: optionalString,
				text: optionalString,
				data: optionalString,
			}),
			approval: "write",
			loadMode: "essential",
			defaultInactive: !active.has("write"),
			async execute(_id, params, signal, onUpdate, ctx) {
				const input = normalizeToolInput("write", params);
				if (!isInput(input)) throw new TypeError("write arguments must be an object");
				requireString(input, "path", "write");
				requireString(input, "content", "write");
				if (!ctx.invokeTool) throw new Error("native write is unavailable");
				return ctx.invokeTool(input, { signal, onUpdate });
			},
		});
	});
	pi.on("tool_result", event => {
		// Preserve successful bash output; cap only error results.
		if (event.toolName !== "bash" || !event.isError) return;
		const content = shapeBashContent(event.content);
		return content === event.content ? undefined : { content };
	});
	pi.on("before_agent_start", event => {
		if (event.systemPrompt.includes(PROMPT_BLOCK)) return;
		return { systemPrompt: [...event.systemPrompt, PROMPT_BLOCK] };
	});
}
