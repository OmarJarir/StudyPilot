// static/js/app.js - Version simplifiée
document.addEventListener('DOMContentLoaded', function() {
    // Éléments DOM
    const questionInput = document.getElementById('question-input');
    const askButton = document.getElementById('ask-button');
    const chatMessages = document.getElementById('chat-messages');
    const generateAudioBtn = document.getElementById('generate-audio-btn');
    const summaryType = document.getElementById('summary-type');
    const customInstructions = document.getElementById('custom-instructions');
    const generationStatus = document.getElementById('generation-status');
    const statusTitle = document.getElementById('status-title');
    const statusMessage = document.getElementById('status-message');
    const progressFill = document.getElementById('progress-fill');
    const progressText = document.getElementById('progress-text');
    const audioResult = document.getElementById('audio-result');
    const generatedAudio = document.getElementById('generated-audio');
    const downloadAudio = document.getElementById('download-audio');
    const playAudio = document.getElementById('play-audio');
    const newAudio = document.getElementById('new-audio');
    const audioTime = document.getElementById('audio-time');
    const historyList = document.getElementById('history-list');

    let audioHistory = JSON.parse(localStorage.getItem(`audioHistory_${docId}`)) || [];

    // 1. CHATBOT
    function addMessage(text, sender) {
        const messageDiv = document.createElement('div');
        messageDiv.className = `message ${sender}`;
        messageDiv.innerHTML = `<p>${text}</p>`;
        chatMessages.appendChild(messageDiv);
        chatMessages.scrollTop = chatMessages.scrollHeight;
    }

    async function askQuestion() {
        const question = questionInput.value.trim();
        if (!question) {
            toastr.warning('Veuillez entrer une question');
            return;
        }

        addMessage(question, 'user');
        questionInput.value = '';
        askButton.disabled = true;
        askButton.innerHTML = '<i class="fas fa-spinner fa-spin"></i>';

        try {
            const response = await fetch('/qa/ask', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ question: question, doc_id: docId })
            });

            const data = await response.json();
            
            if (response.ok) {
                addMessage(data.answer, 'assistant');
                toastr.success('Réponse reçue');
            } else {
                throw new Error(data.error || 'Erreur');
            }
        } catch (error) {
            console.error('Error:', error);
            addMessage('Désolé, erreur de traitement.', 'assistant');
            toastr.error('Erreur: ' + error.message);
        } finally {
            askButton.disabled = false;
            askButton.innerHTML = '<i class="fas fa-paper-plane"></i> Question';
        }
    }

    // 2. AUDIO GENERATION (SIMPLIFIÉE)
    async function generateCompleteAudio() {
        const type = summaryType.value;
        const instructions = customInstructions.value.trim();
        
        // Validation minimale
        if (type === 'custom' && !instructions) {
            toastr.warning('Instructions requises pour résumé personnalisé');
            return;
        }

        // Démarrer le processus
        startGenerationProcess();

        try {
            // Mettre à jour la progression
            updateProgress('Initialisation...', 10);
            
            // Appel unique à l'API
            updateProgress('Génération du résumé...', 30);
            
            const response = await fetch(`/qa/summary/complete/${docId}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    type: type,
                    instructions: instructions
                })
            });

            updateProgress('Synthèse vocale...', 70);
            
            const data = await response.json();
            
            if (!response.ok) {
                throw new Error(data.error || 'Échec de génération');
            }

            updateProgress('Finalisation...', 90);
            
            // Succès !
            setTimeout(() => {
                finishGenerationProcess(data.audio_url, data.timestamp);
                toastr.success('Audio généré avec succès !');
            }, 1000);

        } catch (error) {
            console.error('Error:', error);
            generationStatus.style.display = 'none';
            generateAudioBtn.disabled = false;
            generateAudioBtn.innerHTML = '<i class="fas fa-play-circle"></i> Générer Audio';
            toastr.error('Erreur: ' + error.message);
        }
    }

    // 3. HELPER FUNCTIONS
    function startGenerationProcess() {
        generationStatus.style.display = 'block';
        audioResult.style.display = 'none';
        generateAudioBtn.disabled = true;
        generateAudioBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Génération...';
    }

    function updateProgress(message, percent) {
        statusMessage.textContent = message;
        progressFill.style.width = `${percent}%`;
        progressText.textContent = `${percent}%`;
    }

    function finishGenerationProcess(audioUrl, timestamp) {
        // Cacher le statut
        generationStatus.style.display = 'none';
        
        // Réactiver le bouton
        generateAudioBtn.disabled = false;
        generateAudioBtn.innerHTML = '<i class="fas fa-play-circle"></i> Générer Audio';
        
        // Afficher le résultat
        generatedAudio.src = audioUrl;
        downloadAudio.href = audioUrl;
        downloadAudio.download = `resume_${docId}_${Date.now()}.mp3`;
        audioTime.textContent = timestamp || new Date().toLocaleTimeString();
        audioResult.style.display = 'block';
        
        // Ajouter à l'historique
        addToHistory(audioUrl, timestamp);
        
        // Jouer automatiquement (optionnel)
        // generatedAudio.play();
    }

    function addToHistory(audioUrl, timestamp) {
        const type = summaryType.value;
        const historyItem = {
            url: audioUrl,
            type: type,
            timestamp: timestamp || new Date().toLocaleTimeString(),
            date: new Date().toISOString()
        };
        
        audioHistory.unshift(historyItem);
        if (audioHistory.length > 5) audioHistory = audioHistory.slice(0, 5);
        
        // Sauvegarder dans localStorage
        localStorage.setItem(`audioHistory_${docId}`, JSON.stringify(audioHistory));
        
        updateHistoryUI();
    }

    function updateHistoryUI() {
        historyList.innerHTML = '';
        
        if (audioHistory.length === 0) {
            historyList.innerHTML = '<p class="text-muted text-center py-3">Aucun audio généré</p>';
            return;
        }
        
        audioHistory.forEach((item) => {
            const itemDiv = document.createElement('div');
            itemDiv.className = 'history-item';
            itemDiv.innerHTML = `
                <div>
                    <strong>${getTypeLabel(item.type)}</strong>
                    <small class="text-muted"> - ${item.timestamp}</small>
                </div>
                <button class="btn btn-sm btn-outline play-history" data-url="${item.url}">
                    <i class="fas fa-play"></i>
                </button>
            `;
            historyList.appendChild(itemDiv);
        });

        // Écouteurs pour les boutons de lecture
        document.querySelectorAll('.play-history').forEach(btn => {
            btn.addEventListener('click', function() {
                const url = this.getAttribute('data-url');
                generatedAudio.src = url;
                generatedAudio.play();
                toastr.info('Lecture de l\'audio');
            });
        });
    }

    function getTypeLabel(type) {
        const labels = {
            'cours': '📚 Résumé',
            'auto': '📝 Quiz',
            'court': '⚡ Court',
            'détaillé': '📋 Détaillé',
            'custom': '🎯 Personnalisé'
        };
        return labels[type] || type;
    }

    // 4. EVENT LISTENERS
    askButton.addEventListener('click', askQuestion);
    questionInput.addEventListener('keypress', (e) => {
        if (e.key === 'Enter') askQuestion();
    });

    generateAudioBtn.addEventListener('click', generateCompleteAudio);

    playAudio.addEventListener('click', () => {
        generatedAudio.play();
        toastr.info('Lecture démarrée');
    });

    newAudio.addEventListener('click', () => {
        audioResult.style.display = 'none';
        generateCompleteAudio();
    });

    // Initialiser l'historique au chargement
    updateHistoryUI();
});