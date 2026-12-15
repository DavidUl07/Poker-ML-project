from PokerV3 import PokerGame, RandomAgent, OBS_DIM, N_ACTIONS
from Agents import PGAgent, FrozenAgent
import torch, copy, random

def evaluate(net, numPlayers=2, hands=5000):
    game = PokerGame(playerNum=numPlayers)
    hero = game.players[0]
    hero.agent = FrozenAgent(net)
    for p in game.players[1:]:
        p.agent = RandomAgent()
    total = 0.0
    for i in range(hands):
        game.playHand(resetStacks=True)
        total += (hero.chipcount - hero.startingChips) / game.bigBlind
    return 100 * total / hands

def train(iterations=300, handsPerIter=256, numPlayers=2, snapshotEvery=25):
    random.seed(0)
    torch.manual_seed(0)

    learner = PGAgent(OBS_DIM, N_ACTIONS)
    pool = [RandomAgent()]

    game = PokerGame(playerNum=numPlayers)
    game.players[0].agent = learner
    for p in game.players[1:]:
        p.agent = random.choice(pool)

    for it in range(1, iterations + 1):
        for i in range(handsPerIter):
            game.playHand(resetStacks=True)
        learner.update()
        if it % snapshotEvery == 0:
            average = sum(learner.history) / len(learner.history)
            learner.history = []
            score = evaluate(learner.net, numPlayers)
            print(it, average, score)
            pool.append(FrozenAgent(copy.deepcopy(learner.net)))
            for p in game.players[1:]:
                p.agent = random.choice(pool)
    return learner

if __name__ == '__main__':
    learner = train()
    torch.save(learner.net.state_dict(), 'bot.pt')

