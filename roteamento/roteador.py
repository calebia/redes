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
    Representa um roteador que executa o algoritmo de vetor de distância.
    Otimizado para topologias em estrela com split horizon.
    """

    def __init__(self, my_address, neighbors, my_network, update_interval=1):
        """
        Inicializa o roteador.

        :param my_address: o endereço (IP:porta) deste roteador.
        :param neighbors: um dicionário contendo os vizinhos diretos e o custo do link.
                          ex: {'127.0.0.1:5001': 5, '127.0.0.1:5002': 10}
        :param my_network: a rede que este roteador administra diretamente.
                           ex: '10.0.1.0/24'
        :param update_interval: o intervalo em segundos para enviar atualizações.
        """
        self.my_address = my_address
        self.neighbors = neighbors
        self.my_network = my_network
        self.update_interval = update_interval
        self.iteration = 0
        self.INFINITY = 16  # Métrica infinita para RIP

        self.routing_table = {}
        self.failed_neighbors = set()  # Controle de vizinhos que falharam

        # Adicionando rota para a rede que o roteador administra
        self.routing_table[self.my_network] = {'cost': 0, 'next_hop': self.my_network}
        
        # Preenchendo a tabela de roteamento baseada nas informações dos vizinhos
        for neighbor, cost in self.neighbors.items():
            self.routing_table[neighbor] = {'cost': cost, 'next_hop': neighbor}

        print("Tabela de roteamento inicial:")
        print(json.dumps(self.routing_table, indent=4))

        # Inicia o processo de atualização periódica em uma thread separada
        time.sleep(5)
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
                print(f"Erro durante a atualização periódica: {e}")

            time.sleep(self.update_interval)

    # ------------------ SUMARIZAÇÃO ------------------
    def to_int(self, ip: str) -> int:
        """Converte IP string para inteiro."""
        a, b, c, d = map(int, ip.split('.'))
        return (a << 24) | (b << 16) | (c << 8) | d

    def to_ip(self, x: int) -> str:
        """Converte inteiro para IP string."""
        return ".".join(str((x >> s) & 255) for s in (24, 16, 8, 0))

    def remove_host_bits(self, ip_int: int, mask: int) -> int:
        """Remove bits de host, mantendo apenas a parte de rede."""
        host_bits = 32 - mask
        return (ip_int >> host_bits) << host_bits

    def find_common_prefix_length(self, ip_list, mask):
        """Encontra o comprimento do prefixo comum entre IPs."""
        if not ip_list:
            return 0
            
        first_ip = ip_list[0]
        first_ip_str, _ = first_ip.split('/')
        first_ip_int = self.to_int(first_ip_str)
        first_ip_int = self.remove_host_bits(first_ip_int, mask)

        for prefix_len in range(mask, 0, -1):
            all_match = True
            for ip_cidr in ip_list:
                ip_str, _ = ip_cidr.split('/')
                ip_int = self.to_int(ip_str)
                ip_int = self.remove_host_bits(ip_int, mask)
                
                if (first_ip_int >> (32 - prefix_len)) != (ip_int >> (32 - prefix_len)):
                    all_match = False
                    break
            
            if all_match:
                return prefix_len
                
        return 0

    def summarize_recursive(self, route_list, left, right, result_list, mask, min_mask=16):
        """Recursivamente sumariza rotas usando divisão e conquista."""
        if left > right:
            return 
        
        if left == right:
            result_list.append(route_list[left])
            return

        # Extrai apenas os IPs para verificar se podem ser sumarizados
        ip_list = [route[0] for route in route_list[left:right+1]]
        common_prefix_len = self.find_common_prefix_length(ip_list, mask)

        if common_prefix_len <= min_mask:
            # Não pode sumarizar mais, divide recursivamente
            mid = (left + right) // 2
            self.summarize_recursive(route_list, left, mid, result_list, mask, min_mask)
            self.summarize_recursive(route_list, mid + 1, right, result_list, mask, min_mask)
        else:
            # Pode sumarizar
            max_cost = max(route[1] for route in route_list[left:right+1])
            
            # Pega o primeiro IP e calcula a rede sumarizada
            first_ip_str, _ = route_list[left][0].split('/')
            first_ip_int = self.to_int(first_ip_str)
            summarized_network_int = self.remove_host_bits(first_ip_int, common_prefix_len)
            summarized_ip = self.to_ip(summarized_network_int)
            summarized_cidr = f"{summarized_ip}/{common_prefix_len}"
            
            result_list.append((summarized_cidr, max_cost))

    def _summarize_table(self, table, min_mask: int = 16):
        """
        Sumariza a tabela de roteamento, removendo rotas específicas que foram agregadas.
        """
        summarized = {}
        groups = {}  # next_hop -> [(cidr, cost), ...]

        # Separa rotas CIDR das não-CIDR
        for dst, info in table.items():
            if '/' not in dst:  # Não é uma rede (ex: endereço de vizinho)
                summarized[dst] = info
                continue
            
            next_hop = info['next_hop']
            groups.setdefault(next_hop, []).append((dst, info['cost']))

        # Sumariza cada grupo de rotas com o mesmo next_hop
        for next_hop, routes in groups.items():
            if len(routes) <= 1:
                # Se só tem uma rota, não precisa sumarizar
                for cidr, cost in routes:
                    summarized[cidr] = {'cost': cost, 'next_hop': next_hop}
                continue

            # Ordena as rotas por endereço IP para facilitar sumarização
            routes_sorted = sorted(routes, key=lambda x: self.to_int(x[0].split('/')[0]))
            
            merged_routes = []
            if routes_sorted:
                # Assume máscara /24 como padrão para sumarização
                self.summarize_recursive(routes_sorted, 0, len(routes_sorted) - 1, merged_routes, 24, min_mask)
            
            # Adiciona as rotas sumarizadas à tabela final
            for cidr, cost in merged_routes:
                if self.routing_table.get(cidr):
                    summarized[cidr] = self.routing_table[cidr]
                else:
                    summarized[cidr] = {'cost': cost, 'next_hop': next_hop}

        return summarized

    # ------------------ ENVIO DE ATUALIZAÇÕES COM SPLIT HORIZON ------------------

    def send_updates_to_neighbors(self):
        """
        Envia a tabela de roteamento (sumarizada) para todos os vizinhos.
        Aplica Split Horizon para evitar loops em topologias estrela.
        Detecta vizinhos que falharam e marca suas rotas como inválidas.
        """
        # Sumariza a tabela antes de enviar
        summarized_table = self._summarize_table(self.routing_table)
        self.routing_table = self._summarize_table(self.routing_table)
        # summarized_table = self.routing_table
        
        # Remove rotas com custo infinito antes de enviar (poison reverse)
        clean_table = {}
        for dest, info in summarized_table.items():
            if info['cost'] < self.INFINITY and '/' in dest:
                clean_table[dest] = info

        newly_failed = set()
        recovered_neighbors = set()
        
        for neighbor_address in self.neighbors:
            # 🔧 SPLIT HORIZON: não anuncia para um vizinho as rotas aprendidas dele mesmo
            table_for_neighbor = {}
            for dest, info in clean_table.items():
                # Só envia a rota se o next_hop NÃO for o próprio vizinho que vai receber
                if info['next_hop'] != neighbor_address:
                    table_for_neighbor[dest] = info
                else:
                    print(f"Split Horizon: não enviando rota {dest} para {neighbor_address} (aprendida dele mesmo)")

            payload = {
                "sender_address": self.my_address,
                "routing_table": table_for_neighbor
            }

            url = f'http://{neighbor_address}/receive_update'
            try:
                print(f"Enviando tabela para {neighbor_address} ({len(table_for_neighbor)} rotas)")
                response = requests.post(url, json=payload, timeout=5)
                
                # Se o vizinho estava marcado como falho e agora respondeu
                if neighbor_address in self.failed_neighbors:
                    print(f"Vizinho {neighbor_address} voltou a funcionar!")
                    self.failed_neighbors.remove(neighbor_address)
                    recovered_neighbors.add(neighbor_address)
                    
                    # Restaura imediatamente a rota direta com o custo original
                    original_cost = self.neighbors[neighbor_address]
                    self.routing_table[neighbor_address] = {
                        'cost': original_cost,
                        'next_hop': neighbor_address
                    }
                    print(f"Rota direta restaurada para {neighbor_address} com custo {original_cost}")
                    
            except requests.exceptions.RequestException as e:
                print(f"Não foi possível conectar ao vizinho {neighbor_address}. Erro: {e}")
                
                # Marca o vizinho como falho se não estava marcado antes
                if neighbor_address not in self.failed_neighbors:
                    newly_failed.add(neighbor_address)
                    self.failed_neighbors.add(neighbor_address)

        # Se há novos vizinhos que falharam, marca suas rotas como inválidas
        if newly_failed:
            self._handle_neighbor_failure(newly_failed)
            
        # Se há vizinhos que se recuperaram, força triggered update para acelerar convergência
        if recovered_neighbors:
            print(f"Vizinhos recuperados: {recovered_neighbors}. Enviando triggered update...")
            threading.Thread(target=self._send_triggered_update).start()

    def _handle_neighbor_failure(self, failed_neighbors):
        """
        Trata a falha de vizinhos marcando rotas via esses vizinhos como inválidas.
        """
        routes_changed = False
        
        for dest, info in list(self.routing_table.items()):
            if info['next_hop'] in failed_neighbors:
                print(f"Marcando rota para {dest} como inválida (via {info['next_hop']})")
                self.routing_table[dest]['cost'] = self.INFINITY
                routes_changed = True

        if routes_changed:
            print("Tabela após marcar rotas inválidas:")
            print(json.dumps(self.routing_table, indent=4))
            # Trigger update imediato para propagar a falha
            threading.Thread(target=self._send_triggered_update).start()

    def _send_triggered_update(self):
        """Envia uma atualização imediata quando há mudanças na topologia."""
        time.sleep(1)  # Pequeno delay para evitar tempestade de updates
        print("Enviando triggered update devido a mudança na topologia...")
        self.send_updates_to_neighbors()

    # ------------------ BELLMAN-FORD OTIMIZADO PARA ESTRELA ------------------

    def update_table_using_bellman_ford(self, sender_address, sender_table):
        """
        Atualiza a tabela de roteamento usando o algoritmo de Bellman-Ford.
        Otimizado para topologias estrela - permite aprendizado de rotas via hub.
        """
        if sender_address not in self.routing_table and sender_address not in self.neighbors:
            print(f"Ignorando update de {sender_address} - não é vizinho conhecido")
            return

        self.routing_table[sender_address]['cost'] = self.neighbors[sender_address]
        self.routing_table[sender_address]['next_hop'] = sender_address

        for failed in self.failed_neighbors:
            self.routing_table[failed] = {}
            self.routing_table[failed]['cost'] = self.INFINITY
            self.routing_table[failed]['next_hop'] = failed

        routes_changed = False

        for destination, info in sender_table.items():
            # 🔧 CORREÇÃO: só ignora se o destino for minha própria rede
            if destination == self.my_network:
                print(f"Ignorando rota para minha própria rede: {destination}")
                continue

            # Ignora rotas para si mesmo (endereço do roteador)
            if destination == self.my_address:
                continue

            # 🔧 REMOVIDO: o bloqueio que impedia aprendizado via hub
            # Agora permite aprender rotas mesmo se next_hop apontar para mim
            # (isso é necessário em topologias estrela)

            # Calcula o novo custo via este vizinho

            link_cost = self.neighbors[sender_address]
            new_cost = link_cost + info['cost']

            # Limita o custo ao infinito
            if new_cost >= self.INFINITY:
                new_cost = self.INFINITY

            current_route = self.routing_table.get(destination)

            if current_route is None and sender_address in self.neighbors:
                # Nova rota

                self.routing_table[destination] = {
                    'cost': new_cost,
                    'next_hop': sender_address
                }
                routes_changed = True
                print(f"Nova rota adicionada: {destination} via {sender_address} (custo {new_cost})")
                
            else:
                # Rota existente - verifica se deve atualizar
                should_update = False
                
                if current_route['next_hop'] == sender_address:
                    # Sempre atualiza se a rota atual usa este vizinho (para propagar falhas)
                    should_update = True
                elif new_cost < current_route['cost']:
                    # Atualiza se encontrou caminho melhor
                    should_update = True
                
                if should_update:
                    old_cost = current_route['cost']
                    old_next_hop = current_route['next_hop']
                    
                    self.routing_table[destination] = {
                        'cost': new_cost,
                        'next_hop': sender_address
                    }
                    routes_changed = True
                    
                    print(f"Rota atualizada: {destination} - custo {old_cost}->{new_cost}, next_hop {old_next_hop}->{sender_address}")

        if routes_changed:
            self.iteration += 1
            print(f"Tabela atualizada (iteração {self.iteration}):")
            print(json.dumps(self.routing_table, indent=4))
        self.routing_table = self._summarize_table(self.routing_table)

    # ------------------ LIMPEZA DE ROTAS INVÁLIDAS ------------------
    
    def cleanup_invalid_routes(self):
        """Remove rotas com custo infinito da tabela."""
        routes_to_remove = []
        for dest, info in self.routing_table.items():
            if info['cost'] >= self.INFINITY and dest != self.my_network:
                routes_to_remove.append(dest)
        
        for dest in routes_to_remove:
            del self.routing_table[dest]
            print(f"Removida rota inválida: {dest}")

    # ------------------ DEBUG E ANÁLISE ------------------
    
    def print_topology_analysis(self):
        """Imprime análise da topologia para debug."""
        print("\n=== ANÁLISE DA TOPOLOGIA ===")
        print(f"Roteador: {self.my_address}")
        print(f"Rede própria: {self.my_network}")
        print(f"Vizinhos diretos: {list(self.neighbors.keys())}")
        print(f"Vizinhos falhos: {list(self.failed_neighbors)}")
        
        # Conta rotas por next_hop
        next_hop_count = {}
        for dest, info in self.routing_table.items():
            nh = info['next_hop']
            next_hop_count[nh] = next_hop_count.get(nh, 0) + 1
        
        print("Distribuição de rotas por next_hop:")
        for nh, count in next_hop_count.items():
            print(f"  {nh}: {count} rotas")
        
        # Identifica se é hub (muitas rotas com next_hop diferente do próprio endereço)
        external_routes = sum(1 for info in self.routing_table.values() 
                            if info['next_hop'] not in [self.my_address, self.my_network])
        
        if len(self.neighbors) > 2 and external_routes < len(self.neighbors):
            print("🌟 POSSÍVEL HUB: Este roteador parece ser central na topologia")
        elif external_routes > len(self.neighbors):
            print("📡 SPOKE: Este roteador aprende muitas rotas via outros")
        
        print("============================\n")


# --- API ENDPOINTS ---
app = Flask(__name__)
router_instance = None

@app.route('/routes', methods=['GET'])
def get_routes():
    """Endpoint para visualizar a tabela de roteamento atual."""
    if router_instance:
        # Limpa rotas inválidas antes de mostrar

        router_instance.cleanup_invalid_routes()
        
        return jsonify({
            "message": "Tabela de roteamento atual (otimizada para estrela)",
            "vizinhos": router_instance.neighbors,
            "my_network": router_instance.my_network,
            "my_address": router_instance.my_address,
            "update_interval": router_instance.update_interval,
            "failed_neighbors": list(router_instance.failed_neighbors),
            "routing_table": router_instance.routing_table,
            "summarized_table": router_instance._summarize_table(router_instance.routing_table)
        })
    return jsonify({"error": "Roteador não inicializado"}), 500

@app.route('/topology', methods=['GET'])
def get_topology_analysis():
    """Endpoint para análise da topologia."""
    if router_instance:
        router_instance.print_topology_analysis()
        
        # Conta rotas por next_hop para API
        next_hop_count = {}
        for dest, info in router_instance.routing_table.items():
            nh = info['next_hop']
            next_hop_count[nh] = next_hop_count.get(nh, 0) + 1
        
        return jsonify({
            "router_address": router_instance.my_address,
            "neighbors": list(router_instance.neighbors.keys()),
            "failed_neighbors": list(router_instance.failed_neighbors),
            "routes_by_next_hop": next_hop_count,
            "total_routes": len(router_instance.routing_table)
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

    print(f"Iteração número: {router_instance.iteration}")
    print(f"Recebida atualização de {sender_address} com {len(sender_table)} rotas:")
    print(json.dumps(sender_table, indent=4))

    # Aplica o algoritmo de Bellman-Ford
    router_instance.update_table_using_bellman_ford(sender_address, sender_table)
    
    print("Tabela após atualização ===============")
    print(json.dumps(router_instance.routing_table, indent=4))

    return jsonify({"status": "success", "message": "Update received"}), 200

if __name__ == '__main__':
    parser = ArgumentParser(description="Simulador de roteador com vetor de distância (otimizado para estrela)")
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
        print(f"Erro: arquivo de configuração '{args.file}' não encontrado.")
        exit(1)
    except (KeyError, ValueError) as e:
        print(f"Erro no formato do arquivo CSV: {e}. Verifique as colunas 'vizinho' e 'custo'.")
        exit(1)

    my_full_address = f"127.0.0.1:{args.port}"
    print(f"Endereço: {my_full_address}")
    print(f"Rede local: {args.network}")
    print(f"Vizinhos diretos: {neighbors_config}")
    print(f"Intervalo de atualização: {args.interval}s")
    print("--------------------------------------------------")

    router_instance = Router(
        my_address=my_full_address,
        neighbors=neighbors_config,
        my_network=args.network,
        update_interval=args.interval
    )

    # Inicia o servidor Flask
    app.run(host='0.0.0.0', port=args.port, debug=False)
