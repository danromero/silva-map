/** The part of sql.js the demo uses. */
declare module "sql.js" {
	export type SqlValue = number | string | Uint8Array | null;
	export interface Statement { bind(values: SqlValue[]): boolean; step(): boolean; getAsObject(): Record<string, SqlValue>; free(): boolean }
	export interface Database {
		prepare(sql: string): Statement;
		run(sql: string, values?: SqlValue[]): Database;
		exec(sql: string): { columns: string[]; values: SqlValue[][] }[];
		getRowsModified(): number;
		export(): Uint8Array;
	}
	export default function initSqlJs(options: { locateFile: (file: string) => string }): Promise<{ Database: new (bytes?: Uint8Array) => Database }>;
}
