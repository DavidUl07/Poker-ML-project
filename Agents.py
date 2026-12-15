import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.distributions import Categorical

class PolicyNet(nn.Module):
    def __init__(self, obsDim, nActions, hidden=128):
        super().__init__()
        self.body = nn.Sequential(
            nn.Linear(obsDim, hidden),
            nn.ReLU(),
            nn.Linear(hidden, hidden),
            nn.ReLU(),
        )
        self.policyHead = nn.Linear(hidden, nActions)
        self.valueHead = nn.Linear(hidden, 1)

    def forward(self, x):
        h = self.body(x)
        logits = self.policyHead(h)
        value = self.valueHead(h).squeeze(-1)
        return (logits, value)

def maskedDist(logits, legal):
    mask = torch.full_like(logits, float('-inf'))
    mask[legal]= 0.0
    return Categorical(logits=(logits + mask))

class PGAgent(object):
    def __init__(self, obsDim, nActions,  lr=1e-3, entropyCoef=0.01):
        self.net = PolicyNet(obsDim, nActions)
        self.opt = torch.optim.Adam(self.net.parameters(), lr)
        self.entropyCoef = entropyCoef
        self.logProbs = []
        self.values = []
        self.entropies = []
        self.batch = []
        self.history = []

    def Act(self, obs, legal):
        x = torch.as_tensor(obs)
        logits, value = self.net(x)
        dist = maskedDist(logits, legal)
        action = dist.sample()
        self.logProbs.append(dist.log_prob(action))
        self.values.append(value)
        self.entropies.append(dist.entropy())
        return action.item()

    def HandFinished(self, reward):
        self.history.append(reward)
        if self.logProbs:
            self.batch.append((torch.stack(self.logProbs),
                               torch.stack(self.values),
                               torch.stack(self.entropies),
                               reward))
        self.logProbs, self.values, self.entropies = [], [], []

    def update(self):
        if not self.batch:
            return
        loss = 0.0
        nDecisions = 0
        for logProbs, values, entropies, reward in self.batch:
            G = torch.tensor(reward, dtype=torch.float32)
            advantage =  G - values.detach()
            policyLoss = -(logProbs * advantage).sum()
            valueLoss = ((values - G)**2).sum()
            entropyBonus = entropies.sum()
            loss = loss + policyLoss + 0.5 * valueLoss - self.entropyCoef * entropyBonus
            nDecisions += len(logProbs)
        loss = loss / nDecisions

        self.opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
        self.opt.step()
        self.batch.clear()

class FrozenAgent(object):
    def __init__ (self, net):
        self.net = net

    def Act(self, obs, legal):
        with torch.no_grad():
            logits, value = self.net(torch.as_tensor(obs))
            dist = maskedDist(logits, legal)
            return dist.sample().item()

    def HandFinished(self, reward):
        pass