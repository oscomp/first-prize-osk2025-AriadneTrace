import os

def reader(path):
    # 只在 path 是相对路径时，基于 log_reader.py 的目录拼接
    if not os.path.isabs(path):
        path = os.path.join(os.path.dirname(__file__), path)

    if not os.path.exists(path):
        raise FileNotFoundError(f"Log file not found: {path}")

    with open(path, 'r') as f:
        data = f.readlines()

    for i, d in enumerate(data):
        data[i] = d.strip().split(' ')

    ret = []
    for d in data:
        tmp = dict()
        tmp['time'] = d[3]
        tmp['op'] = d[5]
        tmp['name'] = d[6]
        ret.append(tmp)
    return ret


def ollama_reader(path):
    if not os.path.isabs(path):
        path = os.path.join(os.path.dirname(__file__), path)

    if not os.path.exists(path):
        raise FileNotFoundError(f"Log file not found: {path}")

    with open(path, 'r') as f:
        data = f.readlines()

    for i, d in enumerate(data):
        data[i] = d.strip().split(' ')

    ret = []
    for d in data:
        tmp = dict()
        tmp['time'] = d[0]
        tmp['op'] = "start" if d[2] == "B" else "end"
        tmp['name'] = d[3]
        ret.append(tmp)
    return ret


if __name__ == '__main__':
    data = reader('log/transformer.log')  # 支持相对路径
    print(data)
