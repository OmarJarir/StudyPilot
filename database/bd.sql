-- =====================================================================
-- Script de création unique de la base (application existante + StudyPilot)
-- Pour une base déjà en place, appliquer plutôt database/migrations/001_studypilot.sql
-- =====================================================================
CREATE DATABASE IF NOT EXISTS bd_gestionCours;
USE bd_gestionCours;

CREATE TABLE etudiant (
    id INT AUTO_INCREMENT PRIMARY KEY,
    cne VARCHAR(20) NOT NULL UNIQUE,
    nom VARCHAR(100) NOT NULL,
    prenom VARCHAR(100) NOT NULL,
    date_naissance DATE NOT NULL,
    filiere VARCHAR(100) NOT NULL,
    email VARCHAR(255) NOT NULL UNIQUE,
    password VARCHAR(255) NOT NULL
);

CREATE TABLE documents (
    id INT AUTO_INCREMENT PRIMARY KEY,
    filename VARCHAR(255) NOT NULL,
    content LONGTEXT NOT NULL,
    uploaded_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    etudiant_id INT NOT NULL,
    doc_type VARCHAR(10) NOT NULL DEFAULT 'cours',
    FOREIGN KEY (etudiant_id) REFERENCES etudiant(id)
);
-- Texte page par page (liens vers les passages sources)
CREATE TABLE IF NOT EXISTS document_pages (
    id INT AUTO_INCREMENT PRIMARY KEY,
    document_id INT NOT NULL,
    page_number INT NOT NULL,
    text LONGTEXT NOT NULL,
    CONSTRAINT uq_document_page UNIQUE (document_id, page_number),
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
);

-- Quiz enregistrés (SR-01)
CREATE TABLE IF NOT EXISTS quizzes (
    id INT AUTO_INCREMENT PRIMARY KEY,
    document_id INT NOT NULL,
    etudiant_id INT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    title VARCHAR(255) NOT NULL,
    difficulty VARCHAR(20) NOT NULL DEFAULT 'medium',
    topic VARCHAR(255) NULL,
    kind VARCHAR(20) NOT NULL DEFAULT 'initial',          -- initial | revision
    INDEX ix_quizzes_document (document_id),
    INDEX ix_quizzes_etudiant (etudiant_id),
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
    FOREIGN KEY (etudiant_id) REFERENCES etudiant(id)
);

CREATE TABLE IF NOT EXISTS quiz_questions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    quiz_id INT NOT NULL,
    position INT NOT NULL,
    text TEXT NOT NULL,
    options_json TEXT NOT NULL,                            -- {"A": "...", "B": "..."}
    correct_answer CHAR(1) NOT NULL,
    theme VARCHAR(120) NOT NULL DEFAULT 'Général',
    source_page INT NULL,
    source_excerpt TEXT NULL,
    INDEX ix_quiz_questions_quiz (quiz_id),
    FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE
);

-- Tentatives : chaque passage crée une ligne, rien n'est écrasé (SR-10)
CREATE TABLE IF NOT EXISTS attempts (
    id INT AUTO_INCREMENT PRIMARY KEY,
    quiz_id INT NOT NULL,
    etudiant_id INT NOT NULL,
    submitted_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    score INT NOT NULL,
    total INT NOT NULL,
    kind VARCHAR(20) NOT NULL DEFAULT 'full',              -- full | retry | revision
    parent_attempt_id INT NULL,
    INDEX ix_attempts_quiz (quiz_id),
    INDEX ix_attempts_etudiant (etudiant_id),
    FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE,
    FOREIGN KEY (etudiant_id) REFERENCES etudiant(id),
    FOREIGN KEY (parent_attempt_id) REFERENCES attempts(id)
);

CREATE TABLE IF NOT EXISTS attempt_answers (
    id INT AUTO_INCREMENT PRIMARY KEY,
    attempt_id INT NOT NULL,
    question_id INT NOT NULL,
    chosen CHAR(1) NULL,                                   -- NULL = non répondu
    is_correct BOOLEAN NOT NULL DEFAULT FALSE,             -- calculé par le serveur
    explanation TEXT NULL,                                 -- JSON, généré une seule fois
    CONSTRAINT uq_attempt_question UNIQUE (attempt_id, question_id),
    INDEX ix_attempt_answers_attempt (attempt_id),
    FOREIGN KEY (attempt_id) REFERENCES attempts(id) ON DELETE CASCADE,
    FOREIGN KEY (question_id) REFERENCES quiz_questions(id) ON DELETE CASCADE
);

-- Analyses structurées cours / TD / TP (conservées, non régénérées à chaque visite)
CREATE TABLE IF NOT EXISTS document_analyses (
    id INT AUTO_INCREMENT PRIMARY KEY,
    document_id INT NOT NULL,
    kind VARCHAR(10) NOT NULL,                             -- cours | td | tp
    content LONGTEXT NOT NULL,                             -- JSON
    linked_course_id INT NULL,                             -- TD relié à un cours (TT-08)
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NULL,
    CONSTRAINT uq_document_analysis UNIQUE (document_id, kind),
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
    FOREIGN KEY (linked_course_id) REFERENCES documents(id) ON DELETE SET NULL
);

-- Checklist TP (TT-12)
CREATE TABLE IF NOT EXISTS tp_checklist (
    id INT AUTO_INCREMENT PRIMARY KEY,
    document_id INT NOT NULL,
    etudiant_id INT NOT NULL,
    task_key VARCHAR(50) NOT NULL,
    checked BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uq_checklist_task UNIQUE (document_id, etudiant_id, task_key),
    FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE,
    FOREIGN KEY (etudiant_id) REFERENCES etudiant(id)
);
