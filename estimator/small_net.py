"""A small neural network, written out so we can explain every line.

A layer does three things: multiply each input by a number (a weight), add them
up, and add one more number (a bias). Between layers a simple curve is applied,
because without it many layers would act like one. Training nudges the weights
in the direction that makes the error smaller, over and over.
"""

import numpy as np

# Each curve, and its slope written in terms of the curve's own output.
CURVES = {
    'relu': (lambda a: np.maximum(a, 0), lambda out: (out > 0).astype(float)),
    'tanh': (np.tanh, lambda out: 1 - out ** 2),
    'logsig': (lambda a: 1 / (1 + np.exp(-np.clip(a, -50, 50))), lambda out: out * (1 - out)),
    'none': (lambda a: a, lambda out: np.ones_like(out)),
}


class SmallNet:
    def __init__(self, sizes, curves, seed=0):
        """sizes such as [150, 56, 28, 1]. curves names one curve per layer."""
        dice = np.random.default_rng(seed)
        self.curves = list(curves)
        self.weights = [dice.normal(0, np.sqrt(1 / a), (a, b)) for a, b in zip(sizes, sizes[1:])]
        self.biases = [np.zeros(b) for b in sizes[1:]]

    def count(self):
        """How many numbers training can change."""
        return sum(w.size for w in self.weights) + sum(b.size for b in self.biases)

    def run(self, inputs):
        return self._layers(inputs)[-1]

    def _layers(self, inputs):
        outs = [np.asarray(inputs, float)]
        for w, b, curve in zip(self.weights, self.biases, self.curves):
            outs.append(CURVES[curve][0](outs[-1] @ w + b))
        return outs

    def slopes(self, inputs, error_slope):
        """How the error changes with each weight and bias, working backward."""
        outs = self._layers(inputs)
        back = error_slope(outs[-1])
        steps = []
        for i in reversed(range(len(self.weights))):
            back = back * CURVES[self.curves[i]][1](outs[i + 1])
            steps.append((outs[i].T @ back, back.sum(axis=0)))
            back = back @ self.weights[i].T
        return steps[::-1]

    def train(self, inputs, answers, error_slope, rounds, batch=256, rate=1e-3, seed=0,
              after_round=None):
        """Adam: gradient steps whose size adapts to each weight.

        error_slope(guess, answer) is the slope of the error at each guess.
        after_round(number) may return True to stop.
        """
        dice = np.random.default_rng(seed)
        params = self.weights + self.biases
        mean = [np.zeros_like(p) for p in params]
        square = [np.zeros_like(p) for p in params]
        t = 0
        for number in range(rounds):
            order = dice.permutation(len(inputs))
            for i in range(0, len(order), batch):
                pick = order[i:i + batch]
                steps = self.slopes(inputs[pick],
                                    lambda out: error_slope(out, answers[pick]) / len(pick))
                grads = [w for w, _ in steps] + [b for _, b in steps]
                t += 1
                for p, g, m, s in zip(params, grads, mean, square):
                    m += 0.1 * (g - m)
                    s += 0.001 * (g * g - s)
                    p -= rate * (m / (1 - 0.9 ** t)) / (np.sqrt(s / (1 - 0.999 ** t)) + 1e-8)
            if after_round and after_round(number):
                break

    def copy(self):
        return SmallNet.from_dict(self.to_dict())

    def to_dict(self):
        return {'curves': self.curves, 'weights': [w.tolist() for w in self.weights],
                'biases': [b.tolist() for b in self.biases]}

    @staticmethod
    def from_dict(saved):
        net = SmallNet.__new__(SmallNet)
        net.curves = list(saved['curves'])
        net.weights = [np.array(w, float) for w in saved['weights']]
        net.biases = [np.array(b, float) for b in saved['biases']]
        return net


def squared_error_slope(guess, answer):
    return 2 * (guess - answer)


def smooth_l1_slope(guess, answer):
    """Like squared error for small misses, but one wild reading can't dominate."""
    return np.clip(guess - answer, -1, 1)
