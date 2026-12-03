class QuizValidator:
    def evaluate_answer(self, student_answer, correct_answer):
        return {
            "is_correct": student_answer.strip().lower() == correct_answer.strip().lower(),
            "student_answer": student_answer,
            "correct_answer": correct_answer
        }
