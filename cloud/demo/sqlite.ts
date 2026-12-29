/**
 * D1 and R2 as the Worker's code uses them, over an SQLite database in the page's memory (sql.js), so the public demo runs the
 * Worker's own handlers and rules with nothing behind it. Only what cloud/src calls is here; anything else throws.
 */

import type { Database, SqlValue } from "sql.js";

type Row = Record<string, SqlValue>;
interface Result { results: Row[]; success: true; meta: { changes: number } }

class Statement {
	constructor(private readonly db: Database, private readonly sql: string, private readonly values: SqlValue[] = []) {}

	bind(...values: unknown[]): Statement {
		return new Statement(this.db, this.sql, values.map((value) => {
			if (value === undefined) throw new Error("D1_TYPE_ERROR: undefined can't be bound");
			return typeof value === "boolean" ? Number(value) : (value as SqlValue);
		}));
	}

	/** Runs to the end at once, so a batch can't be interrupted by another request. */
	execute(): Result {
		const statement = this.db.prepare(this.sql);
		try {
			statement.bind(this.values);
			const results: Row[] = [];
			while (statement.step()) results.push(statement.getAsObject());
			const wrote = /^\s*(INSERT|UPDATE|DELETE|REPLACE)\b/i.test(this.sql);
			return { results, success: true, meta: { changes: wrote ? this.db.getRowsModified() : 0 } };
		} finally {
			statement.free();
		}
	}

	async all(): Promise<Result> { return this.execute(); }
	async run(): Promise<Result> { return this.execute(); }
	async first(): Promise<Row | null> { return this.execute().results[0] ?? null; }
}

export function d1(db: Database): D1Database {
	return {
		prepare: (sql: string) => new Statement(db, sql),
		async batch(statements: Statement[]) {
			db.run("BEGIN");
			try {
				const results = statements.map((statement) => statement.execute());
				db.run("COMMIT");
				return results;
			} catch (error) {
				db.run("ROLLBACK");
				throw error;
			}
		},
	} as unknown as D1Database;
}

/** The files, in a table of the same database, so keeping the database keeps them. */
export function r2(db: Database): R2Bucket {
	db.run("CREATE TABLE IF NOT EXISTS demo_files (key TEXT PRIMARY KEY, type TEXT, body BLOB NOT NULL)");
	const find = (key: string) => new Statement(db, "SELECT type, body FROM demo_files WHERE key = ?", [key]).execute().results[0] as { type: string; body: Uint8Array } | undefined;
	return {
		async head(key: string) { return find(key) ? { key } : null; },
		async get(key: string) {
			const file = find(key);
			return file ? { body: file.body, size: file.body.length, httpMetadata: { contentType: file.type } } : null;
		},
		async put(key: string, body: Uint8Array, options: { sha256: string; httpMetadata: { contentType: string } }) {
			const digest = [...new Uint8Array(await crypto.subtle.digest("SHA-256", body as BufferSource))].map((byte) => byte.toString(16).padStart(2, "0")).join("");
			if (digest !== options.sha256) throw new Error("The content doesn't match its hash.");
			db.run("INSERT OR REPLACE INTO demo_files (key, type, body) VALUES (?, ?, ?)", [key, options.httpMetadata.contentType, body]);
		},
		async delete(key: string) { db.run("DELETE FROM demo_files WHERE key = ?", [key]); },
	} as unknown as R2Bucket;
}
