<?php

namespace App\Services;

use InvalidArgumentException;
use RuntimeException;

class PlanningGeneratorService
{
    /**
     * Génère le planning via le solveur SAT Python.
     *
     * L'API publique reste strictement identique à l'ancien service.
     */
    public function generate(string $jour, array $participants, array $modifications): array
    {
        if ($jour === '') {
            throw new InvalidArgumentException('Le jour est obligatoire.');
        }

        $request = [
            'jour' => $jour,
            'participants' => $participants,
            'modifications' => $modifications,
        ];

        $result = $this->runSolver($request);

        if (($result['ok'] ?? false) !== true) {
            $error = $result['error'] ?? 'ERROR';
            $message = $result['message'] ?? 'Erreur lors de la génération du planning.';

            if ($error === 'UNSAT') {
                throw new RuntimeException(
                    'Impossible de générer un planning satisfaisant les contraintes : ' . $message
                );
            }

            throw new RuntimeException($message);
        }

        if (!isset($result['planning']) || !is_array($result['planning'])) {
            throw new RuntimeException(
                'Réponse invalide du solveur SAT : planning absent ou invalide.'
            );
        }

        return $result['planning'];
    }

    /**
     * PHP -> Python : JSON sur stdin, JSON sur stdout.
     *
     * Aucun calcul métier n'est fait ici : PHP joue le rôle d'adaptateur,
     * Python celui de moteur de résolution.
     */
    private function runSolver(array $request): array
    {
        $python = $this->getPythonBinary();
        $script = $this->getSolverScript();

        $payload = json_encode(
            $request,
            JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR
        );

        $command = escapeshellarg($python) . ' ' . escapeshellarg($script);

        $descriptors = [
            0 => ['pipe', 'r'],
            1 => ['pipe', 'w'],
            2 => ['pipe', 'w'],
        ];

        $process = proc_open($command, $descriptors, $pipes);

        if (!is_resource($process)) {
            throw new RuntimeException('Impossible de démarrer le solveur SAT Python.');
        }

        try {
            fwrite($pipes[0], $payload);
            fclose($pipes[0]);

            $stdout = stream_get_contents($pipes[1]);
            fclose($pipes[1]);

            $stderr = stream_get_contents($pipes[2]);
            fclose($pipes[2]);

            $exitCode = proc_close($process);
        } catch (\Throwable $e) {
            foreach ($pipes as $pipe) {
                if (is_resource($pipe)) {
                    fclose($pipe);
                }
            }
            proc_terminate($process);
            throw $e;
        }

        $result = json_decode($stdout, true);

        if (!is_array($result)) {
            $details = trim($stderr);
            throw new RuntimeException(
                'Réponse invalide du solveur SAT.'
                . ($exitCode !== 0 ? " (code retour {$exitCode})" : '')
                . ($details !== '' ? ' ' . $details : '')
            );
        }

        // Le protocole JSON porte l'information fonctionnelle, notamment UNSAT.
        if (($result['ok'] ?? false) === false) {
            return $result;
        }

        if ($exitCode !== 0) {
            throw new RuntimeException(
                "Le solveur SAT a retourné un code inattendu : {$exitCode}."
            );
        }

        return $result;
    }

    private function getPythonBinary(): string
    {
        $configured = getenv('PLANNING_PYTHON');

        if ($configured !== false && $configured !== '') {
            if (!is_executable($configured)) {
                throw new RuntimeException("Python configuré mais non exécutable : {$configured}");
            }

            return $configured;
        }

        throw new RuntimeException(
            'PLANNING_PYTHON n\'est pas configuré. Configurez le Python du venv, par exemple /opt/planning-sat/.venv/bin/python.'
        );
    }

    private function getSolverScript(): string
    {
        $configured = getenv('PLANNING_SOLVER');

        if ($configured !== false && $configured !== '') {
            $script = $configured;
        } else {
            // Le script Python est dans le même dossier que cet adaptateur PHP.
            $script = __DIR__ . '/planning_sat.py';
        }

        if (!is_file($script) || !is_readable($script)) {
            throw new RuntimeException("Solveur SAT introuvable ou illisible : {$script}");
        }

        return $script;
    }
}
