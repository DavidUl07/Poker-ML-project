import PokerV3 as po
import random

def Test5Hands():
    game = po.PokerGame(playerNum=3)
    for i in range(5):
        game.playHand()

def TestGame():
    game = po.PokerGame(playerNum=5)
    game.playGame()
    for p in game.players:
        print(p.name, p.chipcount)

def TestWinDistribution():
    game = po.PokerGame(playerNum=5)
    wins = {p.name: 0 for p in game.players}
    ties = {p.name: 0 for p in game.players}
    for i in range(10000):
        game.playHand()
        winners = game.CheckWinners()
        for p in game.players:
            p.chipcount = 10000
        for w in winners:
            if len(winners) == 1:
                wins[w.name] += 1
            else:
                ties[w.name] += 1

    print("Outright wins:", wins)
    print("Split pots:   ", ties)
    for p in game.players:
        print(p.name, p.chipcount)

def testEngine(numHands):
    game = po.PokerGame(playerNum=5)
    for i in range(numHands):
        game.playHand()
        game.CheckPlayerBust()
        totalChips = 0
        for p in game.players:
            totalChips += p.chipcount
        assert totalChips == 50000, (f'Failed on hand {i+1}')
        if len(game.players) <= 1:
            print(i+1,'Hands played')
            break

class SpyAgent(object):
    def __init__ (self):
        self.rewards = []

    def Act(self, obs, legal):
        act = random.choice(legal)
        #print(legal, '->', act)
        return act
    
    def HandFinished(self, reward):
        self.rewards.append(reward)
    
game = po.PokerGame(playerNum=4)
for p in game.players:
    p.agent = SpyAgent()
for i in range(500):
    game.newHand()
    game.playHand(resetStacks=True)
    print(i + 1, [p.chipcount for p in game.players], [p.agent.rewards[-1] for p in game.players])
    #game.CheckPlayerBust()
    totalChips = 0
    for p in game.players:
        totalChips += p.chipcount
    assert totalChips == 40000, (f'Failed on hand {i+1}')
    if len(game.players) <= 1:
        print(i+1,'Hands played')
        break
for p in game.players:
    reward = 0
    for i in p.agent.rewards:
        reward += i
    print(reward)
