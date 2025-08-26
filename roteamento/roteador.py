# -*- coding: utf-8 -*-

import csv
import json
import threading
import time
from argparse import ArgumentParser

import requests
from flask import Flask, jsonify, request

class Router:
    """
    Representa um roteador que executa o algoritmo de Vetor de Distância.
    """

    def __init__(self, my_address, neighbors, my_network, update_interval=1):
        """
        Inicializa o roteador.

        :param my_address: O endereço (ip:porta) deste roteador.
        :param neighbors: Um dicionário contendo os vizinhos diretos e o custo do link.
                          Ex: {'127.0.0.1:5001': 5, '127.0.0.1:5002': 10}
        :param my_network: A rede que este roteador administra diretamente.
                           Ex: '10.0.1.0/24'
        :param update_interval: O intervalo em segundos para enviar atualizações, o tempo que o roteador espera 
                                antes de enviar atualizações para os vizinhos.        """
        self.my_address = my_address
        self.neighbors = neighbors
        self.my_network = my_network
        self.update_interval = 1

        self.routing_table = {}

        # adding route to the network the router administrates
        self.routing_table[self.my_network] = {'cost': 0, 'next_hop': self.my_network}
        
        # filling the routing table based on the neighbors informations
        for neighbor, cost in self.neighbors.items():
            
            self.routing_table[neighbor] = {'cost': cost, 'next_hop': neighbor}

        print("Tabela de roteamento inicial:")
        print(json.dumps(self.routing_table, indent=4))

        # Inicia o processo de atualização periódica em uma thread separada
        self._start_periodic_updates()

    def _start_periodic_updates(self):
        """Inicia uma thread para enviar atualizações periodicamente."""
        thread = threading.Thread(target=self._periodic_update_loop)
        thread.daemon = True
        thread.start()


    def _periodic_update_loop(self):
        """Loop que envia atualizações de roteamento em intervalos regulares."""
        while True:
            print(f"[{time.ctime()}] Enviando atualizações periódicas para os vizinhos...")
            try:
                self.send_updates_to_neighbors()
            except Exception as e:
                print(f"Erro durante a atualização periódida: {e}")
            time.sleep(self.update_interval)


    #------------------ Sumarizacao

    def toInt(self, ip: str) -> int:
        a, b, c, d = map(int, ip.split('.'))
        return (a << 24) | (b << 16) | (c << 8) | d

    def toIP(self, x: int) -> str:
        return ".".join(str((x >> s) & 255) for s in (24, 16, 8, 0))

    def tiraHost(self, ip_int: int, mask: int) -> int:
        host_bits = 32 - mask
        return (ip_int >> host_bits) << host_bits

    def merge(self, lista, mask): 

        atStr = lista[0]
        at, _ = atStr.split('/')
        at = self.toInt(at)
        at = self.tiraHost(at, mask)

        for pref in range(mask, 0, -1):
            ok = True
            for h in lista:
                ip, _ = h.split('/')
                ip = self.toInt(ip)
                ip = self.tiraHost(ip, mask)
                if (at >> (32-pref)) != (ip >> (32-pref)):
                    ok = False
                    break

            if ok:
                return pref
                
        return 0
    
                    #[ip,custo]       #adc as sumarizacoes
    def tenta(self, lista,      l, r, listaMerge           , mask, limiteMask = 16):
        if(l > r):
            return 
        
        if l == r :
            listaMerge.append(lista[l])
            return
        
        ips = []
        custo = 0
        for ip, c in lista[l:r+1]:
            ips.append(ip)
            custo = max(custo, c)

        tamanhoMask = self.merge(ips[l:r+1], mask)

        if tamanhoMask <=  limiteMask :
            mid = (l+r)//2
            self.tenta(lista, l, mid, listaMerge, mask, limiteMask)
            self.tenta(lista, mid+1, r, listaMerge, mask, limiteMask)
        
        else:
            newIpStr = ips[l]
            newIp, _ = newIpStr.split('/')
            newIp = self.toInt(newIp)
            newIp = self.tiraHost(newIp, tamanhoMask)
            newIp = self.toIP(newIp)
            newIp = newIp + "/" + str(tamanhoMask)

            listaMerge.append((newIp, custo))

        return

    def _summarize_table(self, table, min_max: int = 16):
        out = {}
        groups = {}  # (next_hop, mask) -> [(cidr, cost), ...]

        # Só sumariza o que for CIDR; o resto copia direto
        for dst, info in table.items():
            if '/' not in dst:          # <- chave não é rede (ex.: '127.0.0.1:5001')
                out[dst] = info
                continue
            ip_str, mask_str = dst.split('/')
            mask = int(mask_str)
            nh = info['next_hop']
            groups.setdefault((nh, mask), []).append((dst, info['cost']))

        for (nh, mask), items in groups.items():
            items_sorted = sorted(
                items,
                key=lambda p: self.tiraHost(self.toInt(p[0].split('/')[0]), mask)
            )
            merged_list = []
            if items_sorted:
                self.tenta(items_sorted, 0, len(items_sorted)-1, merged_list, mask, min_max)
            for cidr, cost in merged_list:
                out[cidr] = {'cost': cost, 'next_hop': nh}

        return out
    
    #------------------

    def send_updates_to_neighbors(self):
        """
        Envia a tabela de roteamento (potencialmente sumarizada) para todos os vizinhos.
        """
        # TODO: O código abaixo envia a tabela de roteamento *diretamente*.
        #
        # ESTE TRECHO DEVE SER CHAMAADO APOS A SUMARIZAÇÃO.
        #
        # dica:
        # 1. CRIE UMA CÓPIA da `self.routing_table` NÃO ALTERE ESTA VALOR.
        # 2. IMPLEMENTE A LÓGICA DE SUMARIZAÇÃO nesta cópia.
        # 3. ENVIE A CÓPIA SUMARIZADA no payload, em vez da tabela original.
        
        tabela_para_enviar = self._summarize_table(self.routing_table) # ATENÇÃO: Substitua pela cópia sumarizada.

        payload = {
            "sender_address": self.my_address,
            "routing_table": tabela_para_enviar
        }

        for neighbor_address in self.neighbors:
            url = f'http://{neighbor_address}/receive_update'
            try:
                print(f"Enviando tabela para {neighbor_address}")
                requests.post(url, json=payload, timeout=5)
            except requests.exceptions.RequestException as e:
                print(f"Não foi possível conectar ao vizinho {neighbor_address}. Erro: {e}")

    def update_table_using_bellman_ford(self, sender_address, sender_table):

        if not self.routing_table.get(sender_address):
            return None

        for sender_neighbor, info in sender_table.items():

            new_cost = self.routing_table[sender_address]['cost'] + info['cost']

            if not self.routing_table.get(sender_neighbor):
                self.routing_table[sender_neighbor] = {}
                self.routing_table[sender_neighbor]['cost'] = new_cost
                self.routing_table[sender_neighbor]['next_hop'] = sender_address
            else:
                if self.routing_table[sender_neighbor]['cost'] > new_cost:
                    self.routing_table[sender_neighbor]['cost'] = new_cost
                    self.routing_table[sender_neighbor]['next_hop'] = sender_address



# --- API Endpoints ---
# Instância do Flask e do Roteador (serão inicializadas no main)
app = Flask(__name__)
router_instance = None

@app.route('/routes', methods=['GET'])
def get_routes():
    """Endpoint para visualizar a tabela de roteamento atual."""
    # TODO: Aluno! Este endpoint está parcialmente implementado para ajudar na depuração.
    # Você pode mantê-lo como está ou customizá-lo se desejar.
    # - mantenha o routing_table como parte da resposta JSON.
    if router_instance:
        return jsonify({
            "message": "Não implementado!.",
            "vizinhos" : router_instance.neighbors,
            "my_network": router_instance.my_network,
            "my_address": router_instance.my_address,
            "update_interval": router_instance.update_interval,
            "routing_table": router_instance.routing_table # Exibe a tabela de roteamento atual (a ser implementada)
        })
    return jsonify({"error": "Roteador não inicializado"}), 500

@app.route('/receive_update', methods=['POST'])
def receive_update():
    """Endpoint que recebe atualizações de roteamento de um vizinho."""
    if not request.json:
        return jsonify({"error": "Invalid request"}), 400

    update_data = request.json
    sender_address = update_data.get("sender_address")
    sender_table = update_data.get("routing_table")

    if not sender_address or not isinstance(sender_table, dict):
        return jsonify({"error": "Missing sender_address or routing_table"}), 400

    print(f"Recebida atualização de {sender_address}:")
    print(json.dumps(sender_table, indent=4))

    # TODO: Implemente a lógica de Bellman-Ford aqui.
    #
    # 1. Verifique se o remetente é um vizinho conhecido.
    # 2. Obtenha o custo do link direto para este vizinho a partir de `router_instance.neighbors`.
    # 3. Itere sobre cada rota (`network`, `info`) na `sender_table` recebida.
    # 4. Calcule o novo custo para chegar à `network`:
    #    novo_custo = custo_do_link_direto + info['cost']
    # 5. Verifique sua própria tabela de roteamento:
    #    a. Se você não conhece a `network`, adicione-a à sua tabela com o
    #       `novo_custo` e o `next_hop` sendo o `sender_address`.
    #    b. Se você já conhece a `network`, verifique se o `novo_custo` é menor
    #       que o custo que você já tem. Se for, atualize sua tabela com o
    #       novo custo e o novo `next_hop`.
    #    c. (Opcional, mas importante para robustez): Se o `next_hop` para uma rota
    #       for o `sender_address`, você deve sempre atualizar o custo, mesmo que
    #       seja maior (isso ajuda a propagar notícias de links quebrados).
    #
    # 6. Mantenha um registro se sua tabela mudou ou não. Se mudou, talvez seja
    #    uma boa ideia imprimir a nova tabela no console.

    router_instance.update_table_using_bellman_ford(sender_address, sender_table)
    print(f"Atualização da routing table após recebimento de {sender_address}:")
    print(json.dumps(router_instance.routing_table, indent=4))

    return jsonify({"status": "success", "message": "Update received"}), 200

if __name__ == '__main__':
    parser = ArgumentParser(description="Simulador de Roteador com Vetor de Distância")
    parser.add_argument('-p', '--port', type=int, default=5000, help="Porta para executar o roteador.")
    parser.add_argument('-f', '--file', type=str, required=True, help="Arquivo CSV de configuração de vizinhos.")
    parser.add_argument('--network', type=str, required=True, help="Rede administrada por este roteador (ex: 10.0.1.0/24).")
    parser.add_argument('--interval', type=int, default=10, help="Intervalo de atualização periódica em segundos.")
    args = parser.parse_args()

    # Leitura do arquivo de configuração de vizinhos
    neighbors_config = {}
    try:
        with open(args.file, mode='r') as infile:
            reader = csv.DictReader(infile)
            for row in reader:
                neighbors_config[row['vizinho']] = int(row['custo'])
    except FileNotFoundError:
        print(f"Erro: Arquivo de configuração '{args.file}' não encontrado.")
        exit(1)
    except (KeyError, ValueError) as e:
        print(f"Erro no formato do arquivo CSV: {e}. Verifique as colunas 'vizinho' e 'custo'.")
        exit(1)

    my_full_address = f"127.0.0.1:{args.port}"
    print("--- Iniciando Roteador ---")
    print(f"Endereço: {my_full_address}")
    print(f"Rede Local: {args.network}")
    print(f"Vizinhos Diretos: {neighbors_config}")
    print(f"Intervalo de Atualização: {args.interval}s")
    print("--------------------------")

    router_instance = Router(
        my_address=my_full_address,
        neighbors=neighbors_config,
        my_network=args.network,
        update_interval=args.interval
    )

    # Inicia o servidor Flask
    app.run(host='0.0.0.0', port=args.port, debug=False)