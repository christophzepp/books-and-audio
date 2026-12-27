// Minimal synchronous API used by arr-mcp's three stores. No binary addon or install script.
import { DatabaseSync } from 'node:sqlite';

export default class LocalDatabase extends DatabaseSync {
    constructor(filename) {
        super(filename);
        this.exec('PRAGMA busy_timeout=5000');
    }
    pragma(value) { this.exec('PRAGMA '+value); }
    transaction(operation) {
        return (...args)=>{
            this.exec('BEGIN IMMEDIATE');
            try {
                const result=operation(...args);
                this.exec('COMMIT');
                return result;
            } catch(error) {
                try {this.exec('ROLLBACK');} catch {}
                throw error;
            }
        };
    }
}
