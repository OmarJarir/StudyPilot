-- ...existing code...

ALTER TABLE etudiant
ADD COLUMN password VARCHAR(255) NOT NULL AFTER email;

CREATE TABLE documents (
    id INT AUTO_INCREMENT PRIMARY KEY,
    filename VARCHAR(255) NOT NULL,
    content TEXT NOT NULL,
    uploaded_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    etudiant_id INT NOT NULL,
    FOREIGN KEY (etudiant_id) REFERENCES etudiant(id)
);

-- ...existing code...