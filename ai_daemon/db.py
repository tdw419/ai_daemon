import os
import time
import logging
import json
from datetime import datetime
from typing import Optional, List, Dict, Any, Tuple
import psycopg2
from psycopg2 import pool
from psycopg2.extras import RealDictCursor, execute_values

# Logging setup
logger = logging.getLogger("ai_daemon.db")
if not logger.handlers:
    handler = logging.StreamHandler()
    formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

# DB config
DB_NAME = os.environ.get("AI_DAEMON_DB", "ai_daemon")
DB_USER = os.environ.get("AI_DAEMON_USER", "jericho")
DB_PASS = os.environ.get("AI_DAEMON_PASS", "jericho")
DB_HOST = os.environ.get("AI_DAEMON_HOST", "localhost")
DB_PORT = os.environ.get("AI_DAEMON_PORT", "5432")

class Database:
    _instance = None
    _pool = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(Database, cls).__new__(cls)
        return cls._instance

    def _get_pool(self):
        if self._pool is None:
            try:
                self._pool = pool.SimpleConnectionPool(
                    1, 10,
                    dbname=DB_NAME,
                    user=DB_USER,
                    password=DB_PASS,
                    host=DB_HOST,
                    port=DB_PORT
                )
                logger.info("Database connection pool initialized.")
            except Exception as e:
                logger.error(f"Failed to initialize DB pool: {e}")
                raise
        return self._pool

    def get_conn(self):
        return self._get_pool().getconn()

    def put_conn(self, conn):
        self._get_pool().putconn(conn)

    def execute(self, query: str, params: tuple = None, fetch: bool = False) -> Optional[List[Dict[str, Any]]]:
        conn = self.get_conn()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(query, params)
                res = None
                if fetch:
                    res = cur.fetchall()
                conn.commit()
                return res
        except Exception as e:
            conn.rollback()
            logger.error(f"DB Error executing query: {query}\nParams: {params}\nError: {e}")
            raise
        finally:
            self.put_conn(conn)

    def migrate(self):
        """Creates tables and functions if they don't exist."""
        logger.info("Running DB migrations...")
        
        # Tables
        tables = [
            """
            CREATE TABLE IF NOT EXISTS projects (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL UNIQUE,
                path TEXT NOT NULL,
                language TEXT,
                test_command TEXT,
                status TEXT DEFAULT 'active',
                priority INTEGER DEFAULT 1,
                phase TEXT DEFAULT 'onboard',
                skills TEXT[],
                description TEXT,
                total_tasks INTEGER DEFAULT 0,
                done_tasks INTEGER DEFAULT 0,
                failed_tasks INTEGER DEFAULT 0,
                last_cycle_at TIMESTAMP WITH TIME ZONE,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id SERIAL PRIMARY KEY,
                project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                description TEXT,
                status TEXT DEFAULT 'pending',
                priority INTEGER DEFAULT 1,
                attempt_count INTEGER DEFAULT 0,
                max_attempts INTEGER DEFAULT 3,
                outcome TEXT,
                claimed_at TIMESTAMP WITH TIME ZONE,
                claimed_by TEXT,
                completed_at TIMESTAMP WITH TIME ZONE,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS outcomes (
                id SERIAL PRIMARY KEY,
                project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
                task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
                success BOOLEAN,
                exit_code INTEGER,
                tests_before_pass INTEGER,
                tests_before_total INTEGER,
                tests_after_pass INTEGER,
                tests_after_total INTEGER,
                files_changed TEXT[],
                errors TEXT[],
                strategy TEXT,
                model_used TEXT,
                duration_s FLOAT,
                attempt_number INTEGER,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS brain_decisions (
                id SERIAL PRIMARY KEY,
                project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
                task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
                action TEXT,
                analysis TEXT,
                approach TEXT,
                task_prompt TEXT,
                reasoning TEXT,
                confidence FLOAT,
                model_used TEXT,
                brain_type TEXT,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS project_memory (
                id SERIAL PRIMARY KEY,
                project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE UNIQUE,
                total_cycles INTEGER DEFAULT 0,
                total_successes INTEGER DEFAULT 0,
                total_failures INTEGER DEFAULT 0,
                consecutive_failures INTEGER DEFAULT 0,
                stuck_level INTEGER DEFAULT 0,
                stuck_since TIMESTAMP WITH TIME ZONE,
                phase_cycles INTEGER DEFAULT 0,
                notes TEXT,
                recent_outcomes JSONB DEFAULT '[]',
                strategies_tried JSONB DEFAULT '[]',
                updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS patterns (
                id SERIAL PRIMARY KEY,
                pattern_type TEXT UNIQUE,
                match_triggers TEXT[],
                advice TEXT,
                hit_count INTEGER DEFAULT 0,
                last_seen_at TIMESTAMP WITH TIME ZONE
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS explorations (
                id SERIAL PRIMARY KEY,
                project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
                trigger_type TEXT,
                seed_question TEXT,
                tree_data JSONB,
                top_ideas JSONB,
                contrarian JSONB,
                wildcards JSONB,
                node_count INTEGER,
                depth INTEGER,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS reflections (
                id SERIAL PRIMARY KEY,
                project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
                progress FLOAT,
                approach_quality FLOAT,
                failure_pattern TEXT,
                recommendation TEXT,
                should_pause BOOLEAN DEFAULT FALSE,
                detail TEXT,
                confidence FLOAT DEFAULT 0.5,
                reflections_text TEXT,
                cycle_number INTEGER,
                created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS daemon_state (
                id INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
                started_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
                total_cycles INTEGER DEFAULT 0,
                total_crashes INTEGER DEFAULT 0,
                current_project_id INTEGER REFERENCES projects(id),
                current_task_id INTEGER REFERENCES tasks(id),
                current_phase TEXT,
                paused BOOLEAN DEFAULT FALSE
            )
            """
        ]
        
        for table_sql in tables:
            self.execute(table_sql)
            
        # Initial daemon state
        self.execute("INSERT INTO daemon_state (id) VALUES (1) ON CONFLICT DO NOTHING")
        
        # Schema migrations for existing DBs
        self.execute("ALTER TABLE project_memory ADD COLUMN IF NOT EXISTS phase_cycles INTEGER DEFAULT 0")
        self.execute("ALTER TABLE reflections ADD COLUMN IF NOT EXISTS confidence FLOAT DEFAULT 0.5")
        self.execute("ALTER TABLE reflections ADD COLUMN IF NOT EXISTS reflections_text TEXT")
        
        # Stored Functions
        functions = [
            "DROP FUNCTION IF EXISTS next_project_with_work();",
            """
            CREATE OR REPLACE FUNCTION next_project_with_work()
            RETURNS TABLE(project_id INTEGER) AS $$
            BEGIN
                RETURN QUERY
                SELECT p.id
                FROM projects p
                WHERE p.status IN ('active', 'fixing')
                AND (
                    EXISTS (SELECT 1 FROM tasks t WHERE t.project_id = p.id AND t.status = 'pending')
                    OR p.phase IN ('onboard', 'plan', 'review')
                )
                ORDER BY p.priority DESC, p.last_cycle_at ASC NULLS FIRST
                LIMIT 1;
            END;
            $$ LANGUAGE plpgsql;
            """,
            "DROP FUNCTION IF EXISTS claim_next_task(INTEGER, TEXT);",
            """
            CREATE OR REPLACE FUNCTION claim_next_task(p_project_id INTEGER, p_worker_id TEXT)
            RETURNS TABLE(r_task_id INTEGER, r_title TEXT, r_description TEXT, r_priority INTEGER, r_attempt_count INTEGER) AS $$
            DECLARE
                v_task_id INTEGER;
            BEGIN
                SELECT t.id INTO v_task_id
                FROM tasks t
                WHERE t.project_id = p_project_id
                AND t.status = 'pending'
                ORDER BY t.priority DESC, t.created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1;
                
                IF v_task_id IS NOT NULL THEN
                    UPDATE tasks
                    SET status = 'in_progress',
                        claimed_at = CURRENT_TIMESTAMP,
                        claimed_by = p_worker_id,
                        attempt_count = attempt_count + 1
                    WHERE id = v_task_id;
                    
                    RETURN QUERY 
                    SELECT t.id, t.title, t.description, t.priority, t.attempt_count 
                    FROM tasks t 
                    WHERE t.id = v_task_id;
                END IF;
            END;
            $$ LANGUAGE plpgsql;
            """
        ]
        
        for func_sql in functions:
            self.execute(func_sql)
        
        logger.info("Migrations complete.")

    def recover_orphaned_tasks(self):
        """Resets tasks stuck in 'in_progress' back to 'pending'."""
        logger.info("Recovering orphaned tasks...")
        self.execute(
            "UPDATE tasks SET status = 'pending', claimed_at = NULL, claimed_by = NULL WHERE status = 'in_progress'"
        )

    # High-level API
    def get_project(self, name_or_id) -> Optional[Dict[str, Any]]:
        if isinstance(name_or_id, int):
            res = self.execute("SELECT * FROM projects WHERE id = %s", (name_or_id,), fetch=True)
        else:
            res = self.execute("SELECT * FROM projects WHERE name = %s", (name_or_id,), fetch=True)
        return res[0] if res else None

    def upsert_project(self, name: str, path: str, **kwargs) -> int:
        cols = ["name", "path", "updated_at"]
        vals = [name, path, datetime.now()]
        
        allowed_cols = {
            "language", "test_command", "status", "priority", 
            "phase", "skills", "description"
        }
        
        for k, v in kwargs.items():
            if k in allowed_cols:
                cols.append(k)
                vals.append(v)
            
        placeholders = ", ".join(["%s"] * len(vals))
        set_clause = ", ".join([f"{c} = EXCLUDED.{c}" for c in cols if c != 'name'])
        
        query = f"INSERT INTO projects ({', '.join(cols)}) VALUES ({placeholders}) ON CONFLICT (name) DO UPDATE SET {set_clause} RETURNING id"
        res = self.execute(query, tuple(vals), fetch=True)
        return res[0]['id']

    def add_task(self, project_id: int, title: str, description: str = None, priority: int = 1) -> int:
        res = self.execute(
            "INSERT INTO tasks (project_id, title, description, priority) VALUES (%s, %s, %s, %s) RETURNING id",
            (project_id, title, description, priority),
            fetch=True
        )
        self.execute("UPDATE projects SET total_tasks = total_tasks + 1 WHERE id = %s", (project_id,))
        return res[0]['id']

    def update_task_status(self, task_id: int, status: str, outcome: str = None):
        if status in ('done', 'completed'):
            self.execute(
                "UPDATE tasks SET status = %s, outcome = %s, completed_at = CURRENT_TIMESTAMP WHERE id = %s",
                (status, outcome, task_id)
            )
            self.execute(
                "UPDATE projects SET done_tasks = done_tasks + 1 WHERE id = (SELECT project_id FROM tasks WHERE id = %s)",
                (task_id,)
            )
        elif status == 'failed':
            self.execute(
                "UPDATE tasks SET status = %s, outcome = %s WHERE id = %s",
                (status, outcome, task_id)
            )
            self.execute(
                "UPDATE projects SET failed_tasks = failed_tasks + 1 WHERE id = (SELECT project_id FROM tasks WHERE id = %s)",
                (task_id,)
            )
        else:
            self.execute("UPDATE tasks SET status = %s WHERE id = %s", (status, task_id))

    def record_outcome(self, outcome_data: Dict[str, Any]):
        allowed_cols = {
            "project_id", "task_id", "success", "exit_code", 
            "tests_before_pass", "tests_before_total", "tests_after_pass", 
            "tests_after_total", "files_changed", "errors", "strategy", 
            "model_used", "duration_s", "attempt_number"
        }
        cols = [k for k in outcome_data.keys() if k in allowed_cols]
        vals = [outcome_data[k] for k in cols]
        
        placeholders = ", ".join(["%s"] * len(cols))
        query = f"INSERT INTO outcomes ({', '.join(cols)}) VALUES ({placeholders})"
        self.execute(query, tuple(vals))
        
        success = outcome_data.get('success', False)
        project_id = outcome_data.get('project_id')
        if project_id:
            if success:
                self.execute(
                    "UPDATE project_memory SET total_successes = total_successes + 1, consecutive_failures = 0 WHERE project_id = %s",
                    (project_id,)
                )
            else:
                self.execute(
                    "UPDATE project_memory SET total_failures = total_failures + 1, consecutive_failures = consecutive_failures + 1 WHERE project_id = %s",
                    (project_id,)
                )

    def record_brain_decision(self, decision_data: Dict[str, Any]):
        allowed_cols = {
            "project_id", "task_id", "action", "analysis", "approach",
            "task_prompt", "reasoning", "confidence", "model_used", "brain_type"
        }
        cols = [k for k in decision_data.keys() if k in allowed_cols]
        vals = [decision_data[k] for k in cols]
        
        placeholders = ", ".join(["%s"] * len(cols))
        query = f"INSERT INTO brain_decisions ({', '.join(cols)}) VALUES ({placeholders})"
        self.execute(query, tuple(vals))

    def get_project_memory(self, project_id: int) -> Dict[str, Any]:
        res = self.execute("SELECT * FROM project_memory WHERE project_id = %s", (project_id,), fetch=True)
        if not res:
            self.execute("INSERT INTO project_memory (project_id) VALUES (%s) ON CONFLICT DO NOTHING", (project_id,))
            res = self.execute("SELECT * FROM project_memory WHERE project_id = %s", (project_id,), fetch=True)
        return res[0]

    def get_reflections(self, project_id: int, limit: int = 5) -> List[Dict[str, Any]]:
        return self.execute(
            "SELECT * FROM reflections WHERE project_id = %s ORDER BY created_at DESC LIMIT %s",
            (project_id, limit), fetch=True
        ) or []

    def get_explorations(self, project_id: int, limit: int = 5) -> List[Dict[str, Any]]:
        return self.execute(
            "SELECT * FROM explorations WHERE project_id = %s ORDER BY created_at DESC LIMIT %s",
            (project_id, limit), fetch=True
        ) or []

    def get_relevant_patterns(self, triggers: List[str]) -> List[Dict[str, Any]]:
        # Simple overlap check: pattern match_triggers intersects with provided triggers
        return self.execute(
            "SELECT * FROM patterns WHERE match_triggers && %s",
            (triggers,), fetch=True
        ) or []

    def update_daemon_cycle(self, project_id=None, task_id=None, phase=None):
        self.execute(
            "UPDATE daemon_state SET total_cycles = total_cycles + 1, current_project_id = %s, current_task_id = %s, current_phase = %s WHERE id = 1",
            (project_id, task_id, phase)
        )
        if project_id:
            self.execute("UPDATE projects SET last_cycle_at = CURRENT_TIMESTAMP WHERE id = %s", (project_id,))

# Singleton instance
db = Database()

if __name__ == "__main__":
    print("Testing Database connection and migration...")
    db.migrate()
    pid = db.upsert_project("test_project", "/tmp/test", language="python")
    print(f"Upserted project ID: {pid}")
    tid = db.add_task(pid, "Test Task", "Description of test task")
    print(f"Added task ID: {tid}")
    
    project = db.get_project("test_project")
    print(f"Project path: {project['path']}")
    
    next_pid = db.execute("SELECT project_id FROM next_project_with_work()", fetch=True)
    print(f"Next project ID with work: {next_pid[0]['project_id'] if next_pid else 'None'}")
    
    claimed = db.execute("SELECT * FROM claim_next_task(%s, 'test_worker')", (pid,), fetch=True)
    print(f"Claimed task: {claimed[0] if claimed else 'None'}")
    
    db.update_task_status(tid, "done", "Success")
    print("Task marked done.")
    db.execute("DELETE FROM projects WHERE name = 'test_project'")
    print("Cleaned up test project.")
